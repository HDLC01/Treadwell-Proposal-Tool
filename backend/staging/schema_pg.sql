-- Treadwell staging DATA store — plain Postgres + PostgREST (VPS only).
-- Mirrors supabase_schema.sql MINUS the Supabase-auth coupling: no FK to
-- auth.users and no signup trigger (profiles are upserted by /api/me on login).
-- Runs once via /docker-entrypoint-initdb.d on first `docker compose up`.

create extension if not exists pgcrypto;

-- ── PostgREST roles ────────────────────────────────────────────────────
-- 'authenticator' is the login role PostgREST connects as; it switches to
-- 'service_role' (the configured anon role) per request. service_role bypasses
-- RLS and has full table access — fine here, the db is bound to the internal
-- docker network only (no published port).
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'service_role') then
    create role service_role nologin bypassrls;
  end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticator') then
    create role authenticator noinherit login password 'staging_auth_pw';
  end if;
end $$;
grant service_role to authenticator;

-- ── Tables (same shape as prod) ─────────────────────────────────────────
create table if not exists public.drafts (
  id           text primary key,
  data         jsonb not null default '{}'::jsonb,
  owner_email  text,
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now(),
  deleted_at   timestamptz                        -- NULL = active; set = in Trash
);
alter table public.drafts add column if not exists deleted_at timestamptz;
create index if not exists drafts_updated_idx on public.drafts (updated_at desc);
create index if not exists drafts_active_idx  on public.drafts (updated_at desc) where deleted_at is null;
create index if not exists drafts_trashed_idx on public.drafts (deleted_at desc) where deleted_at is not null;

create table if not exists public.events (
  id           bigint generated always as identity primary key,
  project_id   text,
  actor_email  text,
  action       text not null,
  detail       jsonb not null default '{}'::jsonb,
  created_at   timestamptz not null default now()
);
create index if not exists events_created_idx on public.events (created_at desc);

create table if not exists public.profiles (
  id           uuid primary key,                 -- Supabase auth user id (no FK here)
  email        text,
  full_name    text,
  role         text not null default 'user'   check (role   in ('user','admin','super_admin')),
  status       text not null default 'active' check (status in ('active','paused','banned')),
  banned_at    timestamptz,
  banned_until timestamptz,
  ban_reason   text,
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now()
);
create index if not exists profiles_role_idx  on public.profiles (role);
create index if not exists profiles_email_idx on public.profiles (email);

create or replace function public.set_updated_at() returns trigger as $$
begin new.updated_at = now(); return new; end; $$ language plpgsql;
drop trigger if exists drafts_updated_at on public.drafts;
create trigger drafts_updated_at before update on public.drafts
  for each row execute function public.set_updated_at();
drop trigger if exists profiles_updated_at on public.profiles;
create trigger profiles_updated_at before update on public.profiles
  for each row execute function public.set_updated_at();

-- ⚠ AFTER APPLYING ANY DDL TO A RUNNING STAGING STACK, RELOAD POSTGREST'S SCHEMA CACHE:
--     docker exec treadwell-staging-db psql -U postgres -d treadwell --       -c "notify pgrst, 'reload schema';"
--
-- This file only runs on a FRESH database (docker-entrypoint-initdb.d), so a new table
-- added to an existing staging stack has to be applied by hand — and PostgREST caches the
-- schema at start-up. The failure is genuinely confusing: reads of the new table return
-- 200 while writes return 404 with an empty body, which reads like a routing or
-- permissions problem rather than a stale cache. Cost a round of debugging on
-- 2026-08-03 with calendar_events. Cloud Supabase reloads automatically on migration, so
-- this is a staging-only trap.

-- ── Bid Calendar: Treadwell's own entries ───────────────────────────────
-- Mirror of the prod table in supabase_schema.sql. Staging keeps DATA in this
-- self-hosted Postgres (cloud Supabase is AUTH only), so the DDL has to be applied
-- here too — it is a genuinely separate database, not a copy.
create table if not exists public.calendar_events (
  id               text primary key,
  title            text not null,
  deadline_at      timestamptz,          -- UTC instant; rendered Central by the frontend
  kind             text not null default 'bid',
  customer         text,
  location         text,
  value            numeric(14,2),        -- dollars, never cents
  estimator_email  text,
  stage            text,
  notes            text,
  project_id       text,                 -- optional link to drafts.id; deliberately not an FK
  owner_email      text,
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now(),
  deleted_at       timestamptz           -- soft delete: a lost bid deadline costs a job
);
create index if not exists calendar_events_live_deadline_idx
  on public.calendar_events (deadline_at) where deleted_at is null;
create index if not exists calendar_events_estimator_idx
  on public.calendar_events (estimator_email) where deleted_at is null;
create index if not exists calendar_events_project_idx
  on public.calendar_events (project_id)
  where deleted_at is null and project_id is not null;

-- ── Item Library ────────────────────────────────────────────────────────
-- Materials, and the assemblies built out of them. Standalone: nothing in the
-- estimate/proposal path reads these. Mirrors supabase_schema.sql; see
-- backend/library.py for the reasoning behind the JSONB lines and the missing FK.
create table if not exists public.library_items (
  id           text primary key,
  name         text not null,
  unit         text not null default 'Gal',   -- Gal / Kit / Pint / Each / … freeform
  unit_cost    numeric(12,4),                 -- four places: $85.3827 back-solves from the sheet
  coverage     numeric(12,3),                 -- SF one unit covers; a line may override it
  category     text,
  sku          text,
  vendor       text,
  notes        text,
  owner_email  text,
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now(),
  deleted_at   timestamptz                    -- soft delete: a hand-typed price list
);
create index if not exists library_items_live_name_idx
  on public.library_items (name) where deleted_at is null;
create index if not exists library_items_category_idx
  on public.library_items (category) where deleted_at is null;
-- Item categories per work type (2026-10-28): {work type: Admin category id}. backend/ops/item_categories.sql.
alter table public.library_items add column if not exists material_categories jsonb;
-- The Items tab's Cost Comment (2026-11-04): a free-text note on the price. backend/ops/library_cost_comment.sql.
alter table public.library_items add column if not exists cost_comment text;

create table if not exists public.library_assemblies (
  id           text primary key,
  name         text not null,
  unit         text not null default 'SF',
  -- [{role, item_id, coverage, note}]. item_id is deliberately NOT an FK: a material must stay
  -- deletable while an assembly still references it, and the pricing layer reports that line
  -- as broken rather than the database forbidding the delete or cascading a silent rewrite.
  lines        jsonb not null default '[]'::jsonb,
  category     text,
  description  text,
  owner_email  text,
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now(),
  deleted_at   timestamptz
);
create index if not exists library_assemblies_live_name_idx
  on public.library_assemblies (name) where deleted_at is null;

-- Granted explicitly, NOT left to the blanket grant below.
--
-- Measured on staging 2026-08-05: creating these two tables and re-running the blanket
-- `grant all on all tables` left service_role with ZERO privileges on them — that statement
-- only covers tables that exist when it runs, and the `alter default privileges` line did not
-- cover them either. PostgREST connects as service_role, so the tables read fine and every
-- write failed. A per-table grant beside the table it belongs to cannot be missed when the
-- next table is added.
-- Vendors, so the Items tab offers a dropdown rather than a free-text box that grows three
-- spellings of one supplier. The item keeps `vendor` as TEXT (not an FK) — see supabase_schema.sql
-- for why. Managing this list is admin-only; picking from it is not.
create table if not exists public.library_vendors (
  id           text primary key,
  name         text not null,
  notes        text,
  owner_email  text,
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now(),
  deleted_at   timestamptz
);
create index if not exists library_vendors_live_name_idx
  on public.library_vendors (name) where deleted_at is null;

create table if not exists public.library_divisions (
  id           text primary key,
  name         text not null,
  notes        text,
  owner_email  text,
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now(),
  deleted_at   timestamptz
);
create index if not exists library_divisions_live_name_idx
  on public.library_divisions (name) where deleted_at is null;

create table if not exists public.library_units (
  id           text primary key,
  name         text not null,
  notes        text,
  owner_email  text,
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now(),
  deleted_at   timestamptz
);
create index if not exists library_units_live_name_idx
  on public.library_units (name) where deleted_at is null;

-- Custom labor defaults, 2026-09-17. The "+ Add a labor line" button on the Defaults tab had
-- no handler because there was nowhere to put one: renderDefaultLabor drew a single built-in
-- row out of travelSeed() and nothing stored anything else.
--
-- TRAVEL IS IN HERE, AS ONE RESERVED ROW, since 2026-09-19. Hanz, on the BUILT IN chip the
-- Defaults tab drew beside it: "again this too how can we edit this?" -- and twice before that,
-- "don't put in a hard coded or built in line items". Its rate was a literal in travelSeed() and
-- there was no row to address, so nothing on the page could change it.
--
-- NOBODY CAN DELETE IT, which is what the earlier note here was protecting and what is still
-- true. `travel` is the id migrateModel finds Travel by, and freshModel() seeds a Travel row into
-- every new bid whether or not this table answers -- so a row here OVERRIDES the shipped rate, it
-- does not supply it. list_labor() answering nothing (a soft-deleted row, or a database where
-- this table does not exist at all) puts Travel back on the $33.00/hr in travelSeed() rather than
-- taking it off anybody's estimate. That is why the Defaults tab labels the control Reset and not
-- Remove: Remove is not a thing this row can do.
--
-- SEEDED HERE RATHER THAN CREATED THROUGH THE API on purpose. POST /api/library/labor mints a
-- uuid and `LibraryLaborIn` has no id field, deliberately -- letting a caller name a row is how
-- a second row would come to hold the reserved id. Naming a row is the schema's job, once.
--
-- Soft delete like every other library table, so removing a default cannot take it out of the
-- bids already holding it. rate is numeric(10,2) and NOT NULL: a labor line without a rate is
-- a line that prices at nothing, which is worse than one that refuses to be saved.
create table if not exists public.library_labor (
  id           text primary key,
  name         text not null,
  rate         numeric(10,2) not null default 0,
  unit         text not null default 'hours',
  guys_auto    boolean not null default false,
  sort         integer not null default 0,
  notes        text,
  owner_email  text,
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now(),
  deleted_at   timestamptz
);
create index if not exists library_labor_live_name_idx
  on public.library_labor (name) where deleted_at is null;

-- The one row this table ships with. `on conflict (id) do nothing` so re-running the file leaves
-- an edited rate alone -- the whole point of the row is that somebody can change it. sort = -1
-- puts it first in list_labor()'s order, which is where the Defaults tab has always drawn it.
insert into public.library_labor (id, name, rate, unit, guys_auto, sort)
values ('travel', 'Travel', 33.00, 'hours', true, -1)
on conflict (id) do nothing;

-- WHICH WORK TYPES A DEFAULT BELONGS TO, 2026-09-17. `favorite` says a row IS a default;
-- this says which of the five sheet tabs it opens on.
--
-- EMPTY MEANS EVERY ONE, and that is what makes this additive rather than a migration: every
-- row written before the column existed comes back [] and still applies everywhere, exactly as
-- it did when favorite was the whole story. Nobody wakes up to defaults that stopped appearing.
--
-- The vocabulary is markup.TABS (polish, seal, epoxy, leveling, gyp), imported in library.py
-- rather than retyped. `combo` is NOT one of them: a combo job runs on the epoxy AND polish
-- tabs, so it inherits both lists instead of keeping a third that has to agree with two others.
alter table public.library_items      add column if not exists default_work_types jsonb not null default '[]'::jsonb;
alter table public.library_assemblies add column if not exists default_work_types jsonb not null default '[]'::jsonb;
alter table public.library_labor      add column if not exists default_work_types jsonb not null default '[]'::jsonb;

-- THE LABOR TAB'S OWN FAVORITE, 2026-09-24 -- mirrors supabase_schema.sql exactly (see the note
-- there for the two-step reasoning). Two databases, DDL twice, or one drifts.
alter table public.library_labor add column if not exists favorite boolean not null default true;
alter table public.library_labor alter column favorite set default false;

-- THE DEFAULTS-TAB SLIDER, 2026-10-05 -- one nullable boolean (NULL reads ON); same file as
-- backend/ops/default_on.sql, which is how an already-running database gets it.
alter table public.library_items      add column if not exists default_on boolean;
alter table public.library_assemblies add column if not exists default_on boolean;
alter table public.library_labor      add column if not exists default_on boolean;

-- PHASE 11 (2026-10-12): price breaks, a bulk cost and a coverage basis on a material -- same columns
-- as backend/ops/library_price_breaks.sql, which is how an already-running database gets them. All
-- nullable, no default: a row with none of them prices exactly as before.
alter table public.library_items add column if not exists price_breaks    jsonb;
alter table public.library_items add column if not exists bulk_cost       numeric(12,4);
alter table public.library_items add column if not exists coverage_basis  text
  check (coverage_basis in ('sf', 'lf', 'each'));

-- THE LABOR CALCULATOR'S PER-LINE MODES, 2026-10-06 -- same table as backend/ops/labor_calc.sql,
-- which is how an already-running database gets it. One row per default labor line (a built-in
-- crew id or a library_labor uuid); `mode` is 'sf' (crew + sf_per_day) or 'fixed' (guys + days);
-- `rate` NULL = the company labor rate. The code reads an absent table as "no modes".
create table if not exists public.library_labor_calc (
  line_id        text primary key,
  mode           text not null check (mode in ('sf', 'fixed')),
  crew           numeric(8,2),
  sf_per_day     numeric(12,2),
  hours_per_day  integer not null default 8 check (hours_per_day in (8, 10)),
  guys           numeric(8,2),
  days           numeric(8,2),
  rate           numeric(10,2),
  updated_at     timestamptz not null default now()
);
grant select, insert, update, delete on public.library_labor_calc to service_role;

-- Items and Assemblies, 2026-08-15. Additive, and safe against a volume already holding BETA
-- rows. buy_qty is the "5" of "5 Gal" (so unit_cost can mean what the pail costs); existing rows
-- get 1, which prices exactly as they did before the column existed. cost_updated_at marks a
-- price revision, unlike updated_at which moves on every patch.
alter table public.library_items add column if not exists buy_qty numeric(10,3) not null default 1;
alter table public.library_items add column if not exists divisions jsonb not null default '[]'::jsonb;

-- COVERAGE, WASTE AND ROUNDUP LIVE ON THE MATERIAL (Hanz, 2026-09-21; applied to BOTH databases that
-- day, recorded here 2026-09-30). NULL waste_pct reads as 5 and NULL roundup as true, which were the
-- assembly line's old defaults. Assemblies stopped holding their own copy; see
-- backend/ops/backfill_material_coverage.sql, run before this code reaches a database.
alter table public.library_items add column if not exists waste_pct numeric(5,2);
alter table public.library_items add column if not exists roundup   boolean;
alter table public.library_items add column if not exists cost_updated_at timestamptz;

insert into public.library_divisions (id, name)
values
  ('default-polished-concrete', 'Polished Concrete'),
  ('default-epoxy', 'Epoxy'),
  ('default-gypsum-underlayment', 'Gypsum Underlayment')
on conflict (id) do nothing;

insert into public.library_units (id, name)
values
  ('default-gallon', 'Gallon'),
  ('default-kit', 'Kit'),
  ('default-bag', 'Bag')
on conflict (id) do nothing;

-- Who edited it, 2026-09-04 (Hanz: "in the items tab we must put the name of who created it and
-- who edited it"). Mirrors supabase_schema.sql; owner_email already answered who created it.
-- NULLABLE and never backfilled — a row predating this column was changed by somebody nobody
-- recorded, and the tab shows that as "—" rather than naming the creator. Server-set from the
-- authenticated request, never from the body. Not cost_updated_at, which is a PRICE revision;
-- this moves on any edit, an assembly LINE change included.
alter table public.library_items add column if not exists updated_by text;
alter table public.library_assemblies add column if not exists updated_by text;

-- Dye and the Joint Filler kit, 2026-09-30. Mirrors supabase_schema.sql; see the note there. Two
-- RESERVED rows at literal ids, `on conflict (id) do nothing` so an edited price survives a
-- re-run; delete_item refuses both ids. Kyle's C29/C25 figures (dye is ONE coat; the bid buys
-- two, rows 25 and 26), which price to the cent what the engine's fallback does. Waste is a literal 0 -- a null would read as 5% and raise both prices.
-- waste_pct and roundup are added above, with the other material columns. The third row,
-- remove-existing-jf (2026-10-01), buys nothing: NULL cost and coverage, nothing prices off it.
insert into public.library_items (id, name, unit, buy_qty, unit_cost, coverage, waste_pct, roundup)
values
  ('joint-filler-kit', 'Joint filler, 10 gal kit', 'Kit', 1, 500.00, 3500, 0, true),
  ('dye', 'Dye, per coat', 'SF', 1, 0.14, 1, 0, false),
  ('remove-existing-jf', 'Remove existing joint filler', 'SF', 1, null, null, 0, false)
on conflict (id) do nothing;

-- ── Markup rules ────────────────────────────────────────────────────────
-- The markup chain's rates as editable expressions, one row per line per sheet LAYOUT. Mirrors
-- supabase_schema.sql; see backend/markup.py for why the key is the TAB (Seal / Epoxy blank /
-- Leveling are tabs no work type names), why there is no 'combo', and why `applies` is not the
-- same as a zero formula (the Gyp tabs have NO hard-bid rate — the cell is empty).
--
-- 'global' IS A LAYOUT AND IS NOT A TAB. The four lines that are the same rule on every sheet —
-- hard_bid, bond, travel_lodging ($70 a night), travel_per_diem ($45 a day) — are filed once under
-- it and read BY every tab. ONE HOME PER LINE, not a default a tab may override: two rows for one
-- line is a precedence question, and that question decides a price. Enforced in markup.py, not by
-- a CHECK here, for the reason the layout comment already gives.
create table if not exists public.markup_rules (
  id           text primary key,
  layout       text not null,                 -- polish | seal | epoxy | leveling | gyp | global
  line_key     text not null,                 -- gp | hard_bid | … | travel_lodging (global-only)
  -- An EXPRESSION, not a rate: Gyp's soft-costs cell is a whole IF(OR(...)) that returns the
  -- string "error" rather than guess. NULL when the line does not apply.
  formula      text,
  applies      boolean not null default true, -- false = this tab has no such line at all
  notes        text,
  sort         integer not null default 0,    -- the chain order; it compounds
  owner_email  text,
  created_at   timestamptz not null default now(),
  updated_at   timestamptz,
  deleted_at   timestamptz                    -- soft delete: hand-typed rules that move a bid
);
-- One LIVE rule per (layout, line_key). Partial, so a soft-deleted row does not reserve the key.
create unique index if not exists markup_rules_live_key_idx
  on public.markup_rules (layout, line_key) where deleted_at is null;
create index if not exists markup_rules_live_layout_idx
  on public.markup_rules (layout, sort) where deleted_at is null;
-- Beside the table, per the measured lesson above: the blanket grant only covers tables that
-- exist when it runs, so a table added later reads fine and every write fails.
grant select, insert, update, delete on public.markup_rules to service_role;

-- ── The exact files each sent revision's customer was given ─────────────────
-- Mirrors supabase_schema.sql (section 6b), which explains the table and why the files are base64
-- text rather than bytea. Needs the notify-pgrst reload above when applied to a running stack, and
-- the rest proxy's client_max_body_size (rest-proxy.conf): one row carries a .docx and a PDF, and
-- nginx's 1 MB default is close to that.
create table if not exists public.draft_revision_documents (
  project_id     text not null references public.drafts(id) on delete cascade,
  revision_no    int  not null,
  payload_sha256 text not null,
  docx_b64       text not null,
  docx_sha256    text not null,
  pdf_b64        text not null,
  pdf_sha256     text not null,
  created_by     text,
  created_at     timestamptz not null default now(),
  primary key (project_id, revision_no)
);
grant select, insert, update, delete on public.draft_revision_documents to service_role;

grant select, insert, update, delete on public.library_items to service_role;
grant select, insert, update, delete on public.library_assemblies to service_role;
grant select, insert, update, delete on public.library_vendors to service_role;
grant select, insert, update, delete on public.library_divisions to service_role;
grant select, insert, update, delete on public.library_units to service_role;

-- ── Grants so PostgREST (service_role) can read/write ───────────────────
grant usage on schema public to service_role;
grant all on all tables in schema public to service_role;
grant all on all sequences in schema public to service_role;
alter default privileges in schema public grant all on tables to service_role;
alter default privileges in schema public grant all on sequences to service_role;

-- ── Takeoff condition defaults ──────────────────────────────────────────
-- What a NEW Polish estimate opens ANSWERED for the three Yes/No questions the Takeoff step
-- carries. Mirrors supabase_schema.sql; see backend/condition_defaults.py for why the key
-- vocabulary is closed and checked in Python rather than by a CHECK constraint, and why the
-- workbook CELL each answer writes is not editable.
--
-- NOT APPLIED on either database as of 2026-09-18 — it needs Hanz's go, and it has to land on
-- BOTH or the one that misses it answers 502 on the first save. Until then list_defaults()
-- answers empty by design and every estimate opens with the literals in bid-model.js.
--
-- A row is an OVERRIDE of a shipped constant, and it reaches a BRAND-NEW bid only: a saved
-- estimate keeps the answers it was saved with whatever this table later says.
create table if not exists public.condition_defaults (
  id            text primary key,
  condition_key text not null,                   -- joint_filler | remove_existing_jf | dye
  on_by_default boolean not null default false,  -- the whole of what is editable
  owner_email   text,
  updated_by    text,
  created_at    timestamptz not null default now(),
  updated_at    timestamptz
);
-- One row per condition. PLAIN, not partial: there is deliberately no deleted_at here, because a
-- row is one boolean in front of a constant that is still in the source — the undo is the switch.
create unique index if not exists condition_defaults_key_idx
  on public.condition_defaults (condition_key);
-- LISTED, 2026-10-01 (Hanz: "Everything that is in the defaults and labor tab in the Items and
-- Assemblies appear as grayed out options that can be enabled or not"). Whether a NEW Polish
-- estimate shows this condition's card at all, apart from whether it starts switched on
-- (on_by_default). NULL reads as listed, so a row written before this column existed, and every
-- key with no row, keeps showing its card exactly as before. Additive, no default, no backfill.
alter table public.condition_defaults add column if not exists listed boolean;
-- Beside the table, per the measured lesson this file already records: the blanket grant above
-- only covers tables that existed when it ran, so a table added later reads fine and every write
-- fails.
grant select, insert, update, delete on public.condition_defaults to service_role;

-- PLAN VS ACTUAL SNAPSHOTS (#784). Mirrors supabase_schema.sql; see backend/pva_snapshots.py. One
-- row per listed Project per Central day; a second good run the same day replaces the row.
create table if not exists public.pva_snapshots (
  -- The row's own key: "job:<Job number>", "name:<name>" or "punch:...", as the page uses it.
  project_key text not null,
  -- The day in Central the run belongs to.
  snap_date   date not null,
  -- The row's computed figures: the plan, and the Raken side with its statuses.
  figures     jsonb not null,
  -- When Raken was read (Central, with its offset).
  ran_at      timestamptz,
  primary key (project_key, snap_date)
);
-- Beside the table, per the measured lesson this file already records: the blanket grant above
-- only covers tables that existed when it ran, so a table added later reads fine and every write
-- fails.
grant select, insert, update, delete on public.pva_snapshots to service_role;

-- THE BELL (#969, spec #967). Mirrors supabase_schema.sql; see backend/notification_store.py.
-- One row per thing that happened, recorded once. The source key is unique, so a replay or a
-- retry never makes a second event.
create table if not exists public.notification_events (
  id           bigint generated always as identity primary key,
  -- What happened ("portal_message", "deadline_overdue", ...) and its default level.
  type         text not null,
  level        text not null check (level in ('urgent','normal','info')),
  -- What the card is about: "project" (the Project key), "basisboard", "lead", "item", ...
  subject_kind text not null,
  subject_key  text not null,
  project_key  text,
  proposal_id  text,
  -- Who caused it.
  actor_kind   text not null default 'system' check (actor_kind in ('customer','staff','system')),
  actor_email  text,
  -- When it really happened, and when the tool found out.
  occurred_at  timestamptz not null,
  detected_at  timestamptz not null default now(),
  source       text not null,
  source_key   text not null unique,
  -- The card's plain text: title, body, icon, link.
  data         jsonb not null default '{}'::jsonb,
  is_test      boolean not null default false
);
create index if not exists notification_events_subject_idx
  on public.notification_events (subject_kind, subject_key);

-- One row per (event, person). The id only ever grows: "seen" is up to a row id, never a time.
create table if not exists public.notifications (
  id           bigint generated always as identity primary key,
  event_id     bigint not null references public.notification_events (id) on delete cascade,
  person_email text not null,
  level        text not null check (level in ('urgent','normal','info')),
  -- The event's subject, kept here so a card's rows are read and marked in one statement.
  subject_kind text not null,
  subject_key  text not null,
  read_at      timestamptz,
  read_by      text check (read_by in ('person','system')),
  email_due_at timestamptz,
  emailed_at   timestamptz,
  created_at   timestamptz not null default now(),
  unique (event_id, person_email)
);
create index if not exists notifications_person_subject_idx
  on public.notifications (person_email, subject_kind, subject_key);
create index if not exists notifications_unread_urgent_idx
  on public.notifications (person_email) where level = 'urgent' and read_at is null;

-- One card per (person, subject), updated whenever one of its rows is written or read.
create table if not exists public.notification_cards (
  person_email    text not null,
  subject_kind    text not null,
  subject_key     text not null,
  newest_event_id bigint references public.notification_events (id) on delete set null,
  -- The newest row on the card, and the newest Urgent or Normal one (what the badge counts).
  newest_row_id   bigint not null default 0,
  counted_row_id  bigint not null default 0,
  unread_count    integer not null default 0,
  -- The highest unread level; null when nothing on the card is unread.
  level           text check (level in ('urgent','normal','info')),
  last_changed_at timestamptz not null default now(),
  seen_up_to      bigint not null default 0,
  read_at         timestamptz,
  dismissed_at    timestamptz,
  -- Set while the card holds an unread Urgent event.
  pinned          boolean not null default false,
  primary key (person_email, subject_kind, subject_key)
);
create index if not exists notification_cards_order_idx
  on public.notification_cards (person_email, pinned desc, unread_count desc, last_changed_at desc);

-- Each source's cursor and health: the first-run baseline, the last good read, the first failure.
create table if not exists public.notification_sources (
  source           text primary key,
  read_cursor      text,
  baseline_at      timestamptz,
  last_good_at     timestamptz,
  first_failure_at timestamptz,
  updated_at       timestamptz not null default now()
);

-- The role lists: Billing, Company owner, Estimating head, BD and system alerts.
create table if not exists public.notification_roles (
  role       text not null check (role in ('billing','company_owner','estimating_head','bd',
                                           'system_alerts')),
  email      text not null,
  created_at timestamptz not null default now(),
  primary key (role, email)
);

-- The Foreman directory: the name as written on the calendar bar, other spellings, and whether
-- the Foreman has a sign-in (an email-only Foreman is emailed and gets no bell row).
create table if not exists public.notification_foremen (
  name            text primary key,
  email           text,
  other_spellings text[] not null default '{}',
  has_sign_in     boolean not null default false,
  updated_at      timestamptz not null default now()
);
-- Beside the tables, per the measured lesson this file already records: the blanket grant above
-- only covers tables that existed when it ran, so a table added later reads fine and every write
-- fails.
grant select, insert, update, delete on public.notification_events to service_role;
grant select, insert, update, delete on public.notifications to service_role;
grant select, insert, update, delete on public.notification_cards to service_role;
grant select, insert, update, delete on public.notification_sources to service_role;
grant select, insert, update, delete on public.notification_roles to service_role;
grant select, insert, update, delete on public.notification_foremen to service_role;

-- >>> BD CRM: schema bd. GENERATED by backend/bd/ops/staging_schema.py; do not edit by hand. >>>
-- The BD CRM's private schema (#802, #805), made from backend/bd/migrations/:
-- tests/test_bd_staging_schema.py fails when this part and those files differ. Regenerate it
-- from backend/ with `python -m bd.ops.staging_schema` after changing a migration or grants.sql.
-- On every deploy: bd_app is made if missing; under the runner's advisory lock, schema bd and
-- its ledger are made if missing, each numbered file is applied ONLY IF the ledger lacks it
-- (with its ledger row and grants.sql, in one transaction), and grants.sql is re-applied.
-- Prod never reads this file: there the runner (python -m bd.migrate) is run by hand on
-- Hanz's go.
-- Schema bd is not in PostgREST's schemas, and service_role has no rights in it.

-- bd_app, the BD CRM's own login. Its password here is STAGING-ONLY: never reused anywhere
-- else (prod's bd_app is made by hand and its password lives only in the prod env file).
do $bd_role$
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    begin
      create role bd_app login password 'staging_only_bd_app_pw';
      -- Set with the role, so no later run ever has to write this cluster-wide setting.
      alter role bd_app set search_path = bd, pg_catalog;
    exception when duplicate_object or unique_violation then
      null;  -- made a moment ago by another session
    end;
  end if;
end
$bd_role$;

-- The runner's lock (backend/bd/migrate.py LOCK_KEY), held to the end of this part.
do $bd_lock$ begin perform pg_advisory_lock(198967297); end $bd_lock$;
create schema if not exists bd;
create table if not exists bd.schema_migrations (
  name        text primary key,
  applied_at  timestamptz not null default now()
);

-- 001_schema.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '001_schema.sql') then
    execute $bd_sql$
-- PLACED IN SCHEMA bd (#805). Ported from BD's backend/migrations at BD staging 14ff0d5.
-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates in schema bd. Schema public is not on that path, so nothing here can
-- create in it or resolve a name to it by accident.
-- Changed in the move, and nothing else: every function pins its search_path to bd, pg_catalog,
-- and contacts_summary is created with security_invoker on (it reads as the caller, so row level
-- security on the tables it joins still applies).
set local search_path = bd, pg_catalog;

-- 001: the BD CRM's data model (docs/bd/api-contract.md).
--
-- Conventions
--   * ids are bigint identity columns ("by default", so the fictional seed can keep the mock's ids;
--     a seed must setval() the sequences afterwards, the fixture seed in backend/bd/ops does).
--   * every timestamp is timestamptz (stored UTC); every business DATE is a plain date that is
--     already a Central (America/Chicago) date.
--   * enums are text + CHECK constraints, so a bad value fails at the database too.
--   * "today" and "now" in SQL come from bd_today() / bd_now(), which read the session settings
--     BD's pool copies from backend/bd/bizdate.py on every checkout (and so honour the BD_TODAY test override).
--     Never use now()/current_date for a business date in this schema or in a router's SQL.
--   * DERIVED VALUES THE SERVER OWNS are generated columns, so no client and no router can set
--     them wrongly: contacts.phone_e164, contacts.email_lower, interactions.counts_as_touch.
--     Do not list them in an INSERT or UPDATE (Postgres refuses).

-- ── the business clock ────────────────────────────────────────────────────────────────────────
create or replace function bd_today() returns date
language sql stable
set search_path = bd, pg_catalog
as $$
  select coalesce(nullif(current_setting('bd.today', true), '')::date,
                  (now() at time zone 'America/Chicago')::date)
$$;

create or replace function bd_now() returns timestamptz
language sql stable
set search_path = bd, pg_catalog
as $$
  select coalesce(nullif(current_setting('bd.now', true), '')::timestamptz, now())
$$;

-- The Central calendar date of a moment.
create or replace function bd_date(ts timestamptz) returns date
language sql immutable parallel safe
set search_path = bd, pg_catalog
as $$
  select (ts at time zone 'America/Chicago')::date
$$;

-- "+1XXXXXXXXXX" or null: the same rule as backend/bd/phone.py to_e164 and BD's shared.js e164.
create or replace function bd_e164(phone text) returns text
language sql immutable parallel safe
set search_path = bd, pg_catalog
as $$
  select case
    when d ~ '^1[0-9]{10}$' then '+' || d
    when d ~ '^[0-9]{10}$' then '+1' || d
    else null end
  from (select regexp_replace(coalesce(phone, ''), '[^0-9]', '', 'g') as d) x
$$;

-- ── people who sign in ────────────────────────────────────────────────────────────────────────
create table users (
  id            bigint generated by default as identity primary key,
  email         text not null check (email = lower(btrim(email)) and email like '%@%'),
  name          text not null check (btrim(name) <> ''),
  role          text not null check (role in ('salesperson', 'assistant', 'manager', 'admin', 'super_admin')),
  active        boolean not null default true,
  auth_sub      text,                       -- the Supabase user id (`sub`), set on first sign-in
  last_seen_at  timestamptz,
  created_at    timestamptz not null default bd_now()
);
create unique index users_email_key on users (email);

-- ── companies ─────────────────────────────────────────────────────────────────────────────────
create table companies (
  id               bigint generated by default as identity primary key,
  name             text not null check (btrim(name) <> ''),
  -- normalize.normalize_company(name): set by every insert/rename (NOT NULL on purpose).
  normalized_name  text not null,
  city             text,
  industry         text,
  created_at       timestamptz not null default bd_now()
);
create index companies_normalized_name_idx on companies (normalized_name);

-- ── contacts: one row per person at a company ─────────────────────────────────────────────────
create table contacts (
  id                   bigint generated by default as identity primary key,
  company_id           bigint not null references companies (id),
  name                 text not null check (btrim(name) <> ''),
  title                text,
  email                text,
  email_lower          text generated always as (nullif(lower(btrim(email)), '')) stored,
  phone                text,                 -- as typed or imported ("816.555.0110")
  phone_e164           text generated always as (bd_e164(phone)) stored,
  city                 text,
  industry             text,
  lead_source          text not null default 'Other/Misc',
  stage                text,
  category             text not null default 'bd' check (category in ('bd', 'maintenance')),
  account_type         text,                 -- maintenance only (workbook "Account Type")
  owner_id             bigint references users (id),
  co_owner_id          bigint references users (id),
  -- A workbook co-owner with no login yet ("Troy/Greg" before Greg has a user): the contract's
  -- UserRef {"id": null, "name": "Greg"}. Ignored once co_owner_id is set.
  co_owner_name        text,
  -- Live touches needed a year. Left out on insert it becomes 4 (bd) / 3 (maintenance): see the
  -- trigger below. Routers should still apply settings.default_frequency.
  frequency_per_year   integer not null check (frequency_per_year between 1 and 52),
  confirmed            boolean not null default false,
  importance           integer not null default 1 check (importance between 1 and 3),
  next_step            text,
  next_step_date       date,
  promised_date        date,
  last_quote_date      date,
  -- The duplicate FLAG (never a block): the contact this one may duplicate, and why.
  duplicate_of         bigint references contacts (id) on delete set null,
  duplicate_reason     text check (duplicate_reason in ('Same company name', 'Same email', 'Same phone')),
  source               text not null default 'manual' check (source in ('workbook', 'manual', 'proposal_tool', 'import')),
  tags                 text[] not null default '{}',
  notes                text not null default '',
  archived_at          timestamptz,
  created_at           timestamptz not null default bd_now(),
  check (duplicate_of is null or duplicate_of <> id)
);
create index contacts_company_idx on contacts (company_id);
create index contacts_owner_idx on contacts (owner_id);
create index contacts_email_lower_idx on contacts (email_lower);
create index contacts_phone_e164_idx on contacts (phone_e164);
create index contacts_right10_idx on contacts (right(phone_e164, 10));

create or replace function contacts_default_frequency() returns trigger
language plpgsql
set search_path = bd, pg_catalog
as $$
begin
  if new.frequency_per_year is null then
    new.frequency_per_year := case when new.category = 'maintenance' then 3 else 4 end;
  end if;
  return new;
end
$$;
create trigger contacts_default_frequency
  before insert or update of frequency_per_year, category on contacts
  for each row execute function contacts_default_frequency();

-- ── interactions: every call, voicemail, meeting, email, text, note and hosted event ───────────
create table interactions (
  id               bigint generated by default as identity primary key,
  contact_id       bigint not null references contacts (id),
  kind             text not null check (kind in ('call', 'voicemail', 'meeting', 'email', 'sms', 'note', 'hosted')),
  direction        text check (direction in ('in', 'out')),
  outcome          text,
  -- THE ONE COUNTING RULE (api-contract.md): only a live call, a meeting or a hosted event.
  -- Generated, so neither a client nor a router can set it.
  counts_as_touch  boolean generated always as (
                     kind in ('meeting', 'hosted')
                     or (kind = 'call' and coalesce(outcome, '') in ('answered', 'meeting_set'))) stored,
  occurred_at      timestamptz not null,
  duration_s       integer check (duration_s is null or duration_s >= 0),
  summary          text,
  transcript       text,
  recording_url    text,
  provider         text not null default 'manual',
  external_id      text,
  user_id          bigint references users (id),
  -- The missed-call card: 'sent' (a follow-up went out) or 'none' ("Nothing"), once.
  followup_status  text check (followup_status in ('sent', 'none')),
  followup_at      timestamptz,
  created_at       timestamptz not null default bd_now(),
  unique (provider, external_id),
  -- coalesce: a NULL outcome must FAIL the call/voicemail arms (NULL in (...) is not false).
  check (
    (kind = 'call' and coalesce(outcome, '') in ('answered', 'no_answer', 'meeting_set'))
    or (kind = 'voicemail' and coalesce(outcome, '') = 'voicemail')
    or (kind not in ('call', 'voicemail') and outcome is null))
);
create index interactions_contact_idx on interactions (contact_id, occurred_at desc);
create index interactions_occurred_idx on interactions (occurred_at);

-- ── the weekly 10 ─────────────────────────────────────────────────────────────────────────────
create table task_batches (
  id            bigint generated by default as identity primary key,
  owner_id      bigint not null references users (id),
  week_start    date not null check (extract(isodow from week_start) = 1),
  kind          text not null check (kind in ('friday', 'ten_more')),
  generated_at  timestamptz not null default bd_now()
);
create index task_batches_owner_week_idx on task_batches (owner_id, week_start);

create table tasks (
  id                bigint generated by default as identity primary key,
  batch_id          bigint not null references task_batches (id) on delete cascade,
  contact_id        bigint not null references contacts (id),
  kind              text not null check (kind in ('new', 'followup')),
  reason            text not null default '',
  reasons           text[] not null default '{}',
  score             integer not null default 0,
  status            text not null default 'open' check (status in ('open', 'done', 'snoozed')),
  done_at           timestamptz,
  snoozed_until     date,
  snooze_reason     text,
  -- True while the task is snoozed BECAUSE its contact was archived (a restore reopens it).
  closed_by_archive boolean not null default false,
  created_at        timestamptz not null default bd_now(),
  unique (batch_id, contact_id)
);
create index tasks_contact_idx on tasks (contact_id);

-- ── AI (or fallback) next actions: suggested, then decided by a person ─────────────────────────
create table ai_recommendations (
  id              bigint generated by default as identity primary key,
  contact_id      bigint not null references contacts (id),
  interaction_id  bigint references interactions (id) on delete set null,
  action          text not null,
  due_date        date,
  reason          text not null default '',
  source          text not null check (source in ('ai', 'fallback')),
  status          text not null default 'pending' check (status in ('pending', 'confirmed', 'changed', 'dismissed')),
  created_at      timestamptz not null default bd_now(),
  decided_at      timestamptz,
  decided_by      bigint references users (id)
);
create index ai_recommendations_contact_idx on ai_recommendations (contact_id, status);

-- ── missed-call follow-up drafts ──────────────────────────────────────────────────────────────
create table followup_drafts (
  id                   bigint generated by default as identity primary key,
  contact_id           bigint not null references contacts (id),
  interaction_id       bigint references interactions (id) on delete set null,
  channel              text not null check (channel in ('email', 'sms')),
  to_address           text,                 -- the contract's `to` (a reserved word in SQL)
  subject              text,
  body                 text not null default '',
  source               text not null check (source in ('ai', 'fallback')),
  status               text not null default 'draft' check (status in ('draft', 'sent', 'discarded')),
  sent_interaction_id  bigint references interactions (id) on delete set null,
  created_at           timestamptz not null default bd_now(),
  sent_at              timestamptz,
  check (channel = 'email' or subject is null)
);
create index followup_drafts_interaction_idx on followup_drafts (interaction_id);

-- ── Potential BD Contacts (quotes from the proposal tool) ──────────────────────────────────────
create table candidates (
  id                      bigint generated by default as identity primary key,
  project_id              text not null,     -- the proposal tool's draft uuid
  project_name            text,
  company                 text,              -- as the tool sent it (" Northvane Plastics Inc.")
  contact_name            text,
  email                   text,
  phone                   text,
  quote_total             numeric(14, 2),
  quote_date              date,
  status                  text not null default 'new' check (status in ('new', 'added', 'ignored')),
  possible_duplicate_id   bigint references contacts (id) on delete set null,
  contact_id              bigint references contacts (id) on delete set null,   -- once added
  origin                  text not null default 'pull' check (origin in ('push', 'pull')),
  payload                 jsonb not null default '{}'::jsonb,
  added_by                bigint references users (id),
  created_at              timestamptz not null default bd_now(),
  decided_at              timestamptz
);
-- Idempotent on (project_id, email) (POST /api/admin/bd-candidates).
create unique index candidates_project_email_key on candidates (project_id, (lower(coalesce(email, ''))));

-- ── telephony ─────────────────────────────────────────────────────────────────────────────────
create table integration_events (
  provider        text not null,
  event_id        text not null,
  event_type      text,
  received_at     timestamptz not null default bd_now(),
  payload         jsonb not null default '{}'::jsonb,
  result          text check (result in ('interaction_created', 'interaction_updated', 'unmatched', 'duplicate', 'ignored')),
  interaction_id  bigint references interactions (id) on delete set null,
  primary key (provider, event_id)
);

create table unmatched_calls (
  id                       bigint generated by default as identity primary key,
  provider                 text not null,
  external_id              text,
  kind                     text not null default 'call' check (kind in ('call', 'sms')),
  direction                text check (direction in ('in', 'out')),
  from_e164                text,
  occurred_at              timestamptz not null,
  duration_s               integer,
  summary                  text,
  transcript               text,
  recording_url            text,
  status                   text not null default 'open' check (status in ('open', 'attached', 'dismissed')),
  attached_interaction_id  bigint references interactions (id) on delete set null,
  handled_by               bigint references users (id),
  handled_at               timestamptz,
  created_at               timestamptz not null default bd_now(),
  unique (provider, external_id)
);

-- ── settings: one row per top-level Settings key (appsettings.py merges over its defaults) ──────
create table settings (
  key         text primary key,
  value       jsonb not null,
  updated_at  timestamptz not null default bd_now(),
  updated_by  bigint references users (id)
);

-- ── the audit log and the contact timeline's events ───────────────────────────────────────────
create table events (
  id          bigint generated by default as identity primary key,
  kind        text not null,                 -- the timeline's event.action ("created", "merged", ...)
  actor_id    bigint references users (id),
  contact_id  bigint references contacts (id) on delete cascade,
  detail      text,                          -- the timeline's event.detail
  data        jsonb not null default '{}'::jsonb,
  at          timestamptz not null default bd_now()
);
create index events_contact_idx on events (contact_id, at desc);

-- ── the import log (GET /api/admin/imports) ───────────────────────────────────────────────────
create table imports (
  id                   bigint generated by default as identity primary key,
  file_name            text not null,
  dry_run              boolean not null,
  started_at           timestamptz not null default bd_now(),
  finished_at          timestamptz,
  by_id                bigint references users (id),
  rows_read            integer not null default 0,
  created              integer not null default 0,
  updated              integer not null default 0,
  skipped              integer not null default 0,
  possible_duplicates  integer not null default 0,
  errors               jsonb not null default '[]'::jsonb
);

-- ── contacts_summary: the Contact object, with every derived field ─────────────────────────────
-- Mirrors BDCore.deriveContact (frontend/bd/js/bd-core.js) exactly:
--   * only interactions whose Central date is on or before bd_today() count;
--   * last_live_at        latest touch (counts_as_touch)
--   * last_attempt_at     latest call or voicemail, any outcome
--   * attempts_since_live calls/voicemails that were not touches, after last_live_at (all of them
--                         when there was never a live talk)
--   * touches_this_year   touches dated in bd_today()'s Central calendar year
--   * next_due_date       Central date of last_live_at + floor(365 / frequency) days; maintenance
--                         + 120 days (settings.maintenance_touch_days, read-only); null if never
--   * cadence_status      'never' (no touch) -> 'complete' (touches_this_year >= frequency;
--                         maintenance >= 3 whatever its frequency) -> 'behind' (next_due_date
--                         before today) -> 'on_track'; in that order.
-- A frequency that is missing or < 1 counts as the category default (4 bd / 3 maintenance);
-- the CHECK above already keeps it in 1..52.
create view contacts_summary with (security_invoker = on) as
select
  c.id,
  c.company_id,
  co.name                         as company_name,
  co.normalized_name              as company_normalized_name,
  c.name,
  c.title,
  c.email,
  c.email_lower,
  c.phone,
  c.phone_e164,
  c.city,
  c.industry,
  c.lead_source,
  c.stage,
  c.category,
  c.account_type,
  c.owner_id,
  ou.name                         as owner_name,
  c.co_owner_id,
  coalesce(cu.name, c.co_owner_name) as co_owner_name,
  c.frequency_per_year,
  c.confirmed,
  c.importance,
  c.next_step,
  c.next_step_date,
  c.promised_date,
  c.last_quote_date,
  c.duplicate_of,
  c.duplicate_reason,
  dc.name                         as duplicate_name,
  dco.name                        as duplicate_company,
  c.source,
  c.tags,
  c.notes,
  c.archived_at,
  c.created_at,
  d.last_live_at,
  d.last_attempt_at,
  coalesce(a.attempts_since_live, 0)::integer as attempts_since_live,
  coalesce(d.touches_this_year, 0)::integer   as touches_this_year,
  k.effective_frequency,
  k.touches_needed,
  k.cadence_interval_days,
  (bd_date(d.last_live_at) + k.cadence_interval_days) as next_due_date,
  case
    when d.last_live_at is null then 'never'
    when coalesce(d.touches_this_year, 0) >= k.touches_needed then 'complete'
    when bd_date(d.last_live_at) + k.cadence_interval_days < t.today then 'behind'
    else 'on_track'
  end                             as cadence_status,
  t.today                         as as_of
from contacts c
join companies co on co.id = c.company_id
left join users ou on ou.id = c.owner_id
left join users cu on cu.id = c.co_owner_id
left join contacts dc on dc.id = c.duplicate_of
left join companies dco on dco.id = dc.company_id
cross join lateral (select bd_today() as today) t
cross join lateral (
  select
    f.freq                                                       as effective_frequency,
    case when c.category = 'maintenance' then 3 else f.freq end  as touches_needed,
    case when c.category = 'maintenance' then 120 else 365 / f.freq end as cadence_interval_days
  from (select case when c.frequency_per_year >= 1 then c.frequency_per_year
                    when c.category = 'maintenance' then 3 else 4 end as freq) f
) k
left join lateral (
  select
    max(i.occurred_at) filter (where i.counts_as_touch)                 as last_live_at,
    max(i.occurred_at) filter (where i.kind in ('call', 'voicemail'))   as last_attempt_at,
    count(*) filter (where i.counts_as_touch
                       and bd_date(i.occurred_at) >= make_date(extract(year from t.today)::int, 1, 1)) as touches_this_year
  from interactions i
  where i.contact_id = c.id and bd_date(i.occurred_at) <= t.today
) d on true
left join lateral (
  select count(*) as attempts_since_live
  from interactions i
  where i.contact_id = c.id
    and bd_date(i.occurred_at) <= t.today
    and i.kind in ('call', 'voicemail')
    and not i.counts_as_touch
    and (d.last_live_at is null or i.occurred_at > d.last_live_at)
) a on true;
$bd_sql$;
    insert into bd.schema_migrations (name) values ('001_schema.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 002_import_values_and_event_history.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '002_import_values_and_event_history.sql') then
    execute $bd_sql$
-- PLACED IN SCHEMA bd (#805). Ported from BD's backend/migrations at BD staging 14ff0d5.
-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates in schema bd. Schema public is not on that path, so nothing here can
-- create in it or resolve a name to it by accident.
set local search_path = bd, pg_catalog;

-- 002: two review fixes on top of 001_schema.sql (an applied file is never edited).

-- Review finding DATA-4: a contact's audit trail is never deleted with it. events.contact_id
-- was ON DELETE CASCADE; it now blocks the delete (NO ACTION), as interactions, tasks,
-- ai_recommendations and followup_drafts already do. A contact leaves the app by archiving.
alter table events drop constraint events_contact_id_fkey;
alter table events add constraint events_contact_id_fkey
  foreign key (contact_id) references contacts (id);

-- Review finding DATA-1: what the workbook / CSV import last wrote for each field it may update
-- ({"title": "...", "next_step_date": "2026-11-03", ...}), so re-importing the same file
-- changes nothing and an edit made in the app wins until the file itself changes that field.
alter table contacts add column import_values jsonb not null default '{}'::jsonb;
$bd_sql$;
    insert into bd.schema_migrations (name) values ('002_import_values_and_event_history.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 003_one_friday_batch.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '003_one_friday_batch.sql') then
    execute $bd_sql$
-- PLACED IN SCHEMA bd (#805). Ported from BD's backend/migrations at BD staging 14ff0d5.
-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates in schema bd. Schema public is not on that path, so nothing here can
-- create in it or resolve a name to it by accident.
set local search_path = bd, pg_catalog;

-- 003: one live Friday batch per salesperson per week, enforced by the database (Phase 3).
--
-- The Friday batch is built by the background worker at Friday 16:00 Central AND by an admin's
-- "Run Friday batch now" (POST /api/admin/weekly/run). If both ran at once, two transactions
-- could each find no batch and each insert one. weekly.build_batch also takes a per-owner
-- advisory lock, but this index is the guarantee: the second insert fails, its transaction rolls
-- back (its rollover too), and the caller answers 409.
--
-- "force": true (api-contract.md) replaces the week's batch on purpose. The mock keeps the old
-- batch and its tasks (its open ones snoozed) and adds the new one, so the old row stays, marked
-- replaced_at, and only batches that are not replaced count for the index.
alter table task_batches add column replaced_at timestamptz;

-- A database that somehow already holds two live Friday batches for one owner and week keeps the
-- newest live and marks the older ones replaced, so the index below can be built.
update task_batches b
   set replaced_at = b.generated_at
 where b.kind = 'friday'
   and exists (select 1 from task_batches n
                where n.owner_id = b.owner_id and n.week_start = b.week_start
                  and n.kind = 'friday' and n.id > b.id);

create unique index task_batches_one_friday_key
  on task_batches (owner_id, week_start, kind)
  where kind = 'friday' and replaced_at is null;
$bd_sql$;
    insert into bd.schema_migrations (name) values ('003_one_friday_batch.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 004_cadence_rules.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '004_cadence_rules.sql') then
    execute $bd_sql$
-- PLACED IN SCHEMA bd (#805). Ported from BD's backend/migrations at BD staging 14ff0d5.
-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates in schema bd. Schema public is not on that path, so nothing here can
-- create in it or resolve a name to it by accident.
-- Changed in the move, and nothing else: bd_cadence_frequency pins its search_path to
-- bd, pg_catalog, and contacts_summary is re-created with security_invoker on.
set local search_path = bd, pg_catalog;

-- 004: the cadence rules (decided 2026-11-10).
--
--   * BD contacts follow ONE global cadence (settings.bd_cadence: weekly | monthly | quarterly),
--     which a person can override per contact: "follow up every [cadence] until [date]".
--     After the date the contact falls back to the global cadence. The override is active while
--     cadence_override_until >= today (Central), the last day included.
--   * A maintenance contact is "due" 120 days after its last follow-up (any logged call,
--     voicemail, meeting, hosted event, email or text; a note is not one), or at once when it
--     was never followed up. The view derives it; the weekly list (a later change) pins it.
--   * tasks.kind gains 'maintenance' (the pinned item).
--
-- Everything here is safe to apply twice: functions are `create or replace`, the columns and
-- constraints are dropped/added only when needed, the settings rows are touched only when they
-- need it, and the view is dropped and re-created (create or replace cannot insert columns).

-- ── the cadence word -> live touches a year (the one place SQL knows the table) ────────────────
-- weekly 52, monthly 12, quarterly 4. Anything else counts as quarterly (the default).
create or replace function bd_cadence_frequency(cadence text) returns integer
language sql immutable parallel safe
set search_path = bd, pg_catalog
as $$
  select case cadence when 'weekly' then 52 when 'monthly' then 12 else 4 end
$$;

-- ── tasks: the third kind ──────────────────────────────────────────────────────────────────────
alter table tasks drop constraint if exists tasks_kind_check;
alter table tasks add constraint tasks_kind_check check (kind in ('new', 'followup', 'maintenance'));

-- ── contacts: the per-contact override (both set or both empty) ────────────────────────────────
alter table contacts add column if not exists cadence_override text;
alter table contacts add column if not exists cadence_override_until date;
alter table contacts drop constraint if exists contacts_cadence_override_check;
alter table contacts add constraint contacts_cadence_override_check check (
  (cadence_override is null and cadence_override_until is null)
  or (cadence_override is not null and cadence_override in ('weekly', 'monthly', 'quarterly')
      and cadence_override_until is not null));

-- ── settings: bd_cadence from what the data already does, and default_frequency.bd retired ────
-- The mode of the BD contacts' stored frequency (52 -> weekly, 12 -> monthly, else quarterly), so
-- a database that was running at, say, 12 a year keeps that cadence. Only when there are BD
-- contacts and no bd_cadence row yet: an empty database just uses the default (quarterly).
insert into settings (key, value)
select 'bd_cadence', to_jsonb(case m.f when 52 then 'weekly' when 12 then 'monthly' else 'quarterly' end)
from (select mode() within group (order by frequency_per_year) as f
        from contacts where category = 'bd') m
where m.f is not null
  and not exists (select 1 from settings where key = 'bd_cadence');

update settings set value = value - 'bd'
 where key = 'default_frequency' and jsonb_typeof(value) = 'object' and value ? 'bd';

-- ── contacts_summary: the Contact object, with the cadence and follow-up fields ────────────────
-- What changes from 001 (every other column keeps its meaning):
--   * frequency_per_year is now DERIVED for a BD contact: bd_cadence_frequency(its cadence).
--     A maintenance contact keeps its stored number (3 when it is somehow below 1).
--     stored_frequency_per_year is the column as written.
--   * cadence / cadence_source: BD only. cadence = the active override, else settings.bd_cadence
--     (quarterly when the setting is missing or unreadable); cadence_source 'override' | 'global'.
--     Both null for maintenance.
--   * effective_frequency, touches_needed, cadence_interval_days (365 / frequency as INTEGER
--     division: 7 / 30 / 91; 120 for maintenance), next_due_date and cadence_status keep their
--     formulas; they read the derived frequency.
--   * last_followup_at: latest occurred_at over kinds call, voicemail, meeting, hosted, email,
--     sms (any outcome, never a note), dated on or before today.
--   * maintenance_due_date: Central date of last_followup_at + 120 days (maintenance only; null
--     when never followed up). maintenance_due: maintenance and (never followed up, or
--     maintenance_due_date <= today).
drop view if exists contacts_summary;
create view contacts_summary with (security_invoker = on) as
select
  c.id,
  c.company_id,
  co.name                         as company_name,
  co.normalized_name              as company_normalized_name,
  c.name,
  c.title,
  c.email,
  c.email_lower,
  c.phone,
  c.phone_e164,
  c.city,
  c.industry,
  c.lead_source,
  c.stage,
  c.category,
  c.account_type,
  c.owner_id,
  ou.name                         as owner_name,
  c.co_owner_id,
  coalesce(cu.name, c.co_owner_name) as co_owner_name,
  k.effective_frequency           as frequency_per_year,
  c.frequency_per_year            as stored_frequency_per_year,
  k.cadence,
  k.cadence_source,
  c.cadence_override,
  c.cadence_override_until,
  c.confirmed,
  c.importance,
  c.next_step,
  c.next_step_date,
  c.promised_date,
  c.last_quote_date,
  c.duplicate_of,
  c.duplicate_reason,
  dc.name                         as duplicate_name,
  dco.name                        as duplicate_company,
  c.source,
  c.tags,
  c.notes,
  c.archived_at,
  c.created_at,
  d.last_live_at,
  d.last_attempt_at,
  d.last_followup_at,
  case when c.category = 'maintenance' then bd_date(d.last_followup_at) + 120 end as maintenance_due_date,
  (c.category = 'maintenance'
     and (d.last_followup_at is null or bd_date(d.last_followup_at) + 120 <= t.today)) as maintenance_due,
  coalesce(a.attempts_since_live, 0)::integer as attempts_since_live,
  coalesce(d.touches_this_year, 0)::integer   as touches_this_year,
  k.effective_frequency,
  k.touches_needed,
  k.cadence_interval_days,
  (bd_date(d.last_live_at) + k.cadence_interval_days) as next_due_date,
  case
    when d.last_live_at is null then 'never'
    when coalesce(d.touches_this_year, 0) >= k.touches_needed then 'complete'
    when bd_date(d.last_live_at) + k.cadence_interval_days < t.today then 'behind'
    else 'on_track'
  end                             as cadence_status,
  t.today                         as as_of
from contacts c
join companies co on co.id = c.company_id
left join users ou on ou.id = c.owner_id
left join users cu on cu.id = c.co_owner_id
left join contacts dc on dc.id = c.duplicate_of
left join companies dco on dco.id = dc.company_id
cross join lateral (select bd_today() as today) t
cross join lateral (
  select case when s.v in ('weekly', 'monthly') then s.v else 'quarterly' end as bd_cadence
  from (select (select value #>> '{}' from settings where key = 'bd_cadence') as v) s
) g
cross join lateral (
  select
    case when c.category = 'maintenance' then null
         when c.cadence_override is not null and c.cadence_override_until >= t.today then c.cadence_override
         else g.bd_cadence end as cadence,
    case when c.category = 'maintenance' then null
         when c.cadence_override is not null and c.cadence_override_until >= t.today then 'override'
         else 'global' end as cadence_source
) cd
cross join lateral (
  select
    f.freq                                                       as effective_frequency,
    case when c.category = 'maintenance' then 3 else f.freq end  as touches_needed,
    case when c.category = 'maintenance' then 120 else 365 / f.freq end as cadence_interval_days,
    cd.cadence                                                   as cadence,
    cd.cadence_source                                            as cadence_source
  from (select case when c.category = 'maintenance'
                    then case when c.frequency_per_year >= 1 then c.frequency_per_year else 3 end
                    else bd_cadence_frequency(cd.cadence) end as freq) f
) k
left join lateral (
  select
    max(i.occurred_at) filter (where i.counts_as_touch)                 as last_live_at,
    max(i.occurred_at) filter (where i.kind in ('call', 'voicemail'))   as last_attempt_at,
    max(i.occurred_at) filter (where i.kind in ('call', 'voicemail', 'meeting', 'hosted', 'email', 'sms'))
                                                                        as last_followup_at,
    count(*) filter (where i.counts_as_touch
                       and bd_date(i.occurred_at) >= make_date(extract(year from t.today)::int, 1, 1)) as touches_this_year
  from interactions i
  where i.contact_id = c.id and bd_date(i.occurred_at) <= t.today
) d on true
left join lateral (
  select count(*) as attempts_since_live
  from interactions i
  where i.contact_id = c.id
    and bd_date(i.occurred_at) <= t.today
    and i.kind in ('call', 'voicemail')
    and not i.counts_as_touch
    and (d.last_live_at is null or i.occurred_at > d.last_live_at)
) a on true;
$bd_sql$;
    insert into bd.schema_migrations (name) values ('004_cadence_rules.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 005_account_merge.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '005_account_merge.sql') then
    execute $bd_sql$
-- #811. Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates in schema bd. Schema public is not on that path, so nothing here can
-- create in it or resolve a name to it by accident.
set local search_path = bd, pg_catalog;

-- 005: merging two BD accounts that are one company, and keeping a pair apart (#802 Q21, Q36).
--
-- ADDITIVE ONLY, so it applies to a database holding live rows and keeps every one: nullable
-- columns on companies (null on every account today), one new table, a check and indexes. No row is
-- written or changed. grants.sql walks the catalog, so bd_app gets the new table (row level
-- security, its policy, select/insert/update/delete) with no change to that file.

-- The soft merge's mark. The losing account is never deleted: it points at the account its people
-- moved to, with who and when, and is hidden from the account list, search and the type-ahead.
-- Undo clears all three. A live account has all three null.
alter table companies
  add column merged_into bigint references companies (id),
  add column merged_at   timestamptz,
  add column merged_by   bigint references users (id),
  add constraint companies_merged_check
    check (merged_into is null or (merged_into <> id and merged_at is not null));

create index companies_merged_into_idx on companies (merged_into) where merged_into is not null;

-- Keep separate: one row per pair a person decided are two companies, lower id first, so a pair
-- is stored once whichever way round it was chosen. A kept pair is never listed again.
create table account_pairs_kept (
  account_a   bigint not null references companies (id),
  account_b   bigint not null references companies (id),
  decided_by  bigint not null references users (id),
  decided_at  timestamptz not null default bd_now(),
  primary key (account_a, account_b),
  check (account_a < account_b)
);

create index account_pairs_kept_b_idx on account_pairs_kept (account_b);
$bd_sql$;
    insert into bd.schema_migrations (name) values ('005_account_merge.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 006_any_country_phones.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '006_any_country_phones.sql') then
    execute $bd_sql$
-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file touches in schema bd.
set local search_path = bd, pg_catalog;

-- 006: phone numbers from any country (Hanz, 2026-12-01: "+ country code").
--
-- bd_e164() now also accepts a number typed with + and another country's code, 8 to 15 digits in
-- all ("+44 20 7946 0958" -> "+442079460958"). A + number starting with 1 is a US one, so it is
-- exactly 11 digits. A "(0)" in another country's number is the trunk 0 a UK or European number
-- is written with and is dropped (never from a US one, and the result never starts with 1). Without the +, nothing but a US number is accepted, exactly as before. The same
-- rule as backend/bd/phone.py to_e164 and BD's shared.js e164; tests/test_bd_phone.py runs all three
-- over one table. "Starts with +" = the first character after spaces and tabs, the only leading
-- characters all three read the same.
--
-- ONE SAVED SHAPE CHANGES MEANING: a US number typed with a + but no 1 ("+816 555 0110") was US
-- under the old rule and is a country code (+81) under the new one. Step 1 rewrites those to
-- "+1 816 555 0110" so they stay the same US number. tests/test_bd_migrate_006_phones.py.

-- Step 1, BEFORE the function changes: every saved + number the old rule read as a 10-digit US
-- number gets its 1, so it means the same number under the new rule.
update contacts set phone = regexp_replace(phone, '^([ \t]*)\+', '\1+1 ')
where phone ~ '^[ \t]*\+'
  and phone_e164 ~ '^\+1[0-9]{10}$'
  and regexp_replace(phone, '[^0-9]', '', 'g') ~ '^[0-9]{10}$';

-- Step 2: the new rule.
create or replace function bd_e164(phone text) returns text
language sql immutable parallel safe
set search_path = bd, pg_catalog
as $$
  select case
    when plus and d ~ '^1' then case when d ~ '^1[0-9]{10}$' then '+' || d end
    when plus then case when length(dp) between 8 and 15 and dp !~ '^1' then '+' || dp end
    when d ~ '^1[0-9]{10}$' then '+' || d
    when d ~ '^[0-9]{10}$' then '+1' || d
    else null end
  from (select regexp_replace(coalesce(phone, ''), '[^0-9]', '', 'g') as d,
               regexp_replace(replace(coalesce(phone, ''), '(0)', ''), '[^0-9]', '', 'g') as dp,
               coalesce(phone, '') ~ '^[ \t]*\+' as plus) x
$$;

-- Step 3: contacts.phone_e164 is a STORED generated column, so a changed function does not touch
-- the rows already saved. Rewriting phone with itself makes Postgres derive it again, for the only
-- rows the new rule can change (a number that starts with +). No trigger fires: the one on contacts
-- watches frequency_per_year and category only.
update contacts set phone = phone
where phone ~ '^[ \t]*\+' and phone_e164 is distinct from bd_e164(phone);
$bd_sql$;
    insert into bd.schema_migrations (name) values ('006_any_country_phones.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 007_call_recorder.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '007_call_recorder.sql') then
    execute $bd_sql$
-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates in schema bd.
set local search_path = bd, pg_catalog;

-- 007: the Call recorder (#845, #846). A small app on a salesperson's computer records a call they
-- started from the BD CRM's Call button, turns it into a transcript on that computer, deletes the
-- audio, and sends the transcript here, where it is filed on the contact the call was started from.
--
-- ADDITIVE ONLY, so it applies to a database holding live rows and keeps every one: two new tables,
-- nothing else is written or changed. grants.sql walks the catalog, so bd_app gets both tables (row
-- level security, its policy, select/insert/update/delete) with no change to that file.
-- tests/test_bd_migrate_007_recorder.py.

-- A recorder key: what one person's recorder signs its requests with. The super admin makes it on the
-- BD Admin page and sees it once; only its SHA-256 is kept (the key is 32 random bytes, so a plain hash
-- is enough to look it up and useless to anyone who reads it). `hint` is the key's first characters,
-- to tell two keys apart in the list. A key acts as its person on the recorder routes only. Turning a
-- key off keeps the row (who it was for, when it was last seen). last_seen_at is the heartbeat: every
-- poll and upload sets it, and the Call button warns when the person's recorder has not been seen
-- for about 30 seconds.
create table recorder_keys (
  id             bigint generated by default as identity primary key,
  user_id        bigint not null references users (id),
  label          text not null check (btrim(label) <> '' and length(label) <= 120),
  key_hash       text not null check (key_hash ~ '^[0-9a-f]{64}$'),
  hint           text not null,
  created_by     bigint references users (id),
  created_at     timestamptz not null default bd_now(),
  last_seen_at   timestamptz,
  turned_off_at  timestamptz,
  turned_off_by  bigint references users (id),
  check (turned_off_at is null or turned_off_at >= created_at)
);
create unique index recorder_keys_hash_key on recorder_keys (key_hash);
create index recorder_keys_user_idx on recorder_keys (user_id);

-- A call intent: one click of a Call button, "this person is calling this contact now". The recorder
-- polls for its person's latest unused one from the last 2 minutes and records only then, so a call
-- nobody started from the CRM is never recorded. Each recording uses up exactly one intent (a second
-- click is a second recording; a double click within 3 seconds is one click, and a click made before
-- a recording was filed is never handed out after it): used_at and the recorder's call id are set
-- together when the upload files the call; interaction_id is that call (null again if the entry is
-- deleted). merged_at: when the person's own log of this call from the after-a-call sheet and the
-- recording became one call on the timeline (either may arrive first), so it happens once.
create table call_intents (
  id                bigint generated by default as identity primary key,
  user_id           bigint not null references users (id),
  contact_id        bigint not null references contacts (id) on delete cascade,
  phone             text,
  created_at        timestamptz not null default bd_now(),
  used_at           timestamptz,
  recorder_call_id  text,
  interaction_id    bigint references interactions (id) on delete set null,
  merged_at         timestamptz,
  check ((used_at is null and recorder_call_id is null and interaction_id is null)
         or (used_at is not null and recorder_call_id is not null)),
  check (merged_at is null or used_at is not null)
);
create index call_intents_user_idx on call_intents (user_id, created_at desc);
create index call_intents_contact_idx on call_intents (contact_id);
$bd_sql$;
    insert into bd.schema_migrations (name) values ('007_call_recorder.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 008_call_summary.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '008_call_summary.sql') then
    execute $bd_sql$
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
$bd_sql$;
    insert into bd.schema_migrations (name) values ('008_call_summary.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 009_recorder_computer.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '009_recorder_computer.sql') then
    execute $bd_sql$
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
$bd_sql$;
    insert into bd.schema_migrations (name) values ('009_recorder_computer.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 010_last_connection.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '010_last_connection.sql') then
    execute $bd_sql$
-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates in schema bd.
set local search_path = bd, pg_catalog;

-- 010: Last connection (#858, GLOSSARY.md). Numbered 010 because 009 is taken by #852, built at the
-- same time on another branch.
--
-- contacts_summary gains ONE derived column, last_connection_at: the latest occurred_at, dated on or
-- before today (Central), of an entry that counts as a touch (counts_as_touch: a call where someone
-- talked, a meeting, a hosted event) or is an email or text the contact sent us (kind email or sms,
-- direction 'in'). Emails and texts we sent, voicemails, calls nobody answered and notes never count.
-- Every other column keeps its name, place and formula: last_live_at, the cadence fields and the
-- score's inputs do not change.
--
-- ADDITIVE ONLY: no table, row or privilege changes. `create or replace view` keeps the view (and
-- its grants) and may only add a column at the END, which is what it does, so it applies to a
-- database holding live rows and is safe to apply twice. A later migration that re-creates the view
-- must keep this column (bd/company_facts.py and bd/routers/accounts.py read it).
create or replace view contacts_summary with (security_invoker = on) as
select
  c.id,
  c.company_id,
  co.name                         as company_name,
  co.normalized_name              as company_normalized_name,
  c.name,
  c.title,
  c.email,
  c.email_lower,
  c.phone,
  c.phone_e164,
  c.city,
  c.industry,
  c.lead_source,
  c.stage,
  c.category,
  c.account_type,
  c.owner_id,
  ou.name                         as owner_name,
  c.co_owner_id,
  coalesce(cu.name, c.co_owner_name) as co_owner_name,
  k.effective_frequency           as frequency_per_year,
  c.frequency_per_year            as stored_frequency_per_year,
  k.cadence,
  k.cadence_source,
  c.cadence_override,
  c.cadence_override_until,
  c.confirmed,
  c.importance,
  c.next_step,
  c.next_step_date,
  c.promised_date,
  c.last_quote_date,
  c.duplicate_of,
  c.duplicate_reason,
  dc.name                         as duplicate_name,
  dco.name                        as duplicate_company,
  c.source,
  c.tags,
  c.notes,
  c.archived_at,
  c.created_at,
  d.last_live_at,
  d.last_attempt_at,
  d.last_followup_at,
  case when c.category = 'maintenance' then bd_date(d.last_followup_at) + 120 end as maintenance_due_date,
  (c.category = 'maintenance'
     and (d.last_followup_at is null or bd_date(d.last_followup_at) + 120 <= t.today)) as maintenance_due,
  coalesce(a.attempts_since_live, 0)::integer as attempts_since_live,
  coalesce(d.touches_this_year, 0)::integer   as touches_this_year,
  k.effective_frequency,
  k.touches_needed,
  k.cadence_interval_days,
  (bd_date(d.last_live_at) + k.cadence_interval_days) as next_due_date,
  case
    when d.last_live_at is null then 'never'
    when coalesce(d.touches_this_year, 0) >= k.touches_needed then 'complete'
    when bd_date(d.last_live_at) + k.cadence_interval_days < t.today then 'behind'
    else 'on_track'
  end                             as cadence_status,
  t.today                         as as_of,
  d.last_connection_at
from contacts c
join companies co on co.id = c.company_id
left join users ou on ou.id = c.owner_id
left join users cu on cu.id = c.co_owner_id
left join contacts dc on dc.id = c.duplicate_of
left join companies dco on dco.id = dc.company_id
cross join lateral (select bd_today() as today) t
cross join lateral (
  select case when s.v in ('weekly', 'monthly') then s.v else 'quarterly' end as bd_cadence
  from (select (select value #>> '{}' from settings where key = 'bd_cadence') as v) s
) g
cross join lateral (
  select
    case when c.category = 'maintenance' then null
         when c.cadence_override is not null and c.cadence_override_until >= t.today then c.cadence_override
         else g.bd_cadence end as cadence,
    case when c.category = 'maintenance' then null
         when c.cadence_override is not null and c.cadence_override_until >= t.today then 'override'
         else 'global' end as cadence_source
) cd
cross join lateral (
  select
    f.freq                                                       as effective_frequency,
    case when c.category = 'maintenance' then 3 else f.freq end  as touches_needed,
    case when c.category = 'maintenance' then 120 else 365 / f.freq end as cadence_interval_days,
    cd.cadence                                                   as cadence,
    cd.cadence_source                                            as cadence_source
  from (select case when c.category = 'maintenance'
                    then case when c.frequency_per_year >= 1 then c.frequency_per_year else 3 end
                    else bd_cadence_frequency(cd.cadence) end as freq) f
) k
left join lateral (
  select
    max(i.occurred_at) filter (where i.counts_as_touch)                 as last_live_at,
    max(i.occurred_at) filter (where i.kind in ('call', 'voicemail'))   as last_attempt_at,
    max(i.occurred_at) filter (where i.kind in ('call', 'voicemail', 'meeting', 'hosted', 'email', 'sms'))
                                                                        as last_followup_at,
    max(i.occurred_at) filter (where i.counts_as_touch
                                  or (i.kind in ('email', 'sms') and i.direction = 'in'))
                                                                        as last_connection_at,
    count(*) filter (where i.counts_as_touch
                       and bd_date(i.occurred_at) >= make_date(extract(year from t.today)::int, 1, 1)) as touches_this_year
  from interactions i
  where i.contact_id = c.id and bd_date(i.occurred_at) <= t.today
) d on true
left join lateral (
  select count(*) as attempts_since_live
  from interactions i
  where i.contact_id = c.id
    and bd_date(i.occurred_at) <= t.today
    and i.kind in ('call', 'voicemail')
    and not i.counts_as_touch
    and (d.last_live_at is null or i.occurred_at > d.last_live_at)
) a on true;
$bd_sql$;
    insert into bd.schema_migrations (name) values ('010_last_connection.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 011_start_week.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '011_start_week.sql') then
    execute $bd_sql$
-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates or changes in schema bd.
set local search_path = bd, pg_catalog;

-- 011: the Start week (#866, GLOSSARY.md). A Maintenance account can be given the Monday of the week
-- its first follow-up comes up, so a batch of accounts made Maintenance at once can be staggered
-- (RJ's priority clients one a week, the rest later) instead of all falling due together.
--
--   * companies.start_week: a date or null, always a Monday (the BD week runs Monday to Sunday, in
--     Central business dates). It belongs to the account; it is read only for its maintenance people.
--     Null on every account already there: they behave exactly as before.
--   * bd_list_week(): the Monday of the week whose list is being looked at or built. It is this
--     week's Monday (of bd_today()), unless a weekly build has set bd.list_week for its own
--     transaction: the Friday build makes NEXT week's list (scored as of Friday), and an account whose
--     start week is that next week belongs on it (bd/weekly.py _transaction sets it).
--   * contacts_summary keeps every column's name, place and type. Two formulas change, both for a
--     maintenance person only, and both stay as they were when the account has no start week:
--       maintenance_due_date = the later of the start week and the last follow-up + 120 days (the day
--                              the follow-up is, or was, due); null only when never followed up and
--                              no start week.
--       maintenance_due      = the start week has come (it is bd_list_week() or earlier; for this
--                              week's Monday that is "today or earlier", a start week being a Monday)
--                              AND, as before, never followed up or the last follow-up + 120 days is
--                              today or earlier.
--     So before its start week an account's people are never due, whatever their history; from that
--     week the normal rule; and once a follow-up is logged the next one is 120 days after it (a start
--     week earlier than that no longer matters). bd-core.js maintenanceDueDate / isMaintenanceDue
--     are the page's copy; tests/test_bd_cadence_start_week.py holds the two together.
--   * contacts_summary gains ONE column at the END, start_week (the account's), for the payloads and
--     the page's twin.
--
-- ADDITIVE ONLY: one nullable column and its check, and `create or replace view`, which keeps the
-- view and its grants and may only add a column at the end. It applies to a database holding live
-- rows and keeps every one. grants.sql walks the catalog, so bd_app's privileges need no change.
-- A later migration that re-creates the view must keep these formulas and this column.
-- tests/test_bd_migrate_011_start_week.py.
alter table companies add column if not exists start_week date;
alter table companies drop constraint if exists companies_start_week_monday;
alter table companies add constraint companies_start_week_monday
  check (start_week is null or extract(isodow from start_week) = 1);

create or replace function bd_list_week() returns date
language sql stable
set search_path = bd, pg_catalog
as $$
  select coalesce(nullif(current_setting('bd.list_week', true), '')::date,
                  bd_today() - (extract(isodow from bd_today())::integer - 1))
$$;

create or replace view contacts_summary with (security_invoker = on) as
select
  c.id,
  c.company_id,
  co.name                         as company_name,
  co.normalized_name              as company_normalized_name,
  c.name,
  c.title,
  c.email,
  c.email_lower,
  c.phone,
  c.phone_e164,
  c.city,
  c.industry,
  c.lead_source,
  c.stage,
  c.category,
  c.account_type,
  c.owner_id,
  ou.name                         as owner_name,
  c.co_owner_id,
  coalesce(cu.name, c.co_owner_name) as co_owner_name,
  k.effective_frequency           as frequency_per_year,
  c.frequency_per_year            as stored_frequency_per_year,
  k.cadence,
  k.cadence_source,
  c.cadence_override,
  c.cadence_override_until,
  c.confirmed,
  c.importance,
  c.next_step,
  c.next_step_date,
  c.promised_date,
  c.last_quote_date,
  c.duplicate_of,
  c.duplicate_reason,
  dc.name                         as duplicate_name,
  dco.name                        as duplicate_company,
  c.source,
  c.tags,
  c.notes,
  c.archived_at,
  c.created_at,
  d.last_live_at,
  d.last_attempt_at,
  d.last_followup_at,
  case when c.category = 'maintenance' then greatest(bd_date(d.last_followup_at) + 120, co.start_week) end
                                  as maintenance_due_date,
  (c.category = 'maintenance'
     and coalesce(co.start_week <= bd_list_week(), true)
     and (d.last_followup_at is null or bd_date(d.last_followup_at) + 120 <= t.today)) as maintenance_due,
  coalesce(a.attempts_since_live, 0)::integer as attempts_since_live,
  coalesce(d.touches_this_year, 0)::integer   as touches_this_year,
  k.effective_frequency,
  k.touches_needed,
  k.cadence_interval_days,
  (bd_date(d.last_live_at) + k.cadence_interval_days) as next_due_date,
  case
    when d.last_live_at is null then 'never'
    when coalesce(d.touches_this_year, 0) >= k.touches_needed then 'complete'
    when bd_date(d.last_live_at) + k.cadence_interval_days < t.today then 'behind'
    else 'on_track'
  end                             as cadence_status,
  t.today                         as as_of,
  d.last_connection_at,
  co.start_week
from contacts c
join companies co on co.id = c.company_id
left join users ou on ou.id = c.owner_id
left join users cu on cu.id = c.co_owner_id
left join contacts dc on dc.id = c.duplicate_of
left join companies dco on dco.id = dc.company_id
cross join lateral (select bd_today() as today) t
cross join lateral (
  select case when s.v in ('weekly', 'monthly') then s.v else 'quarterly' end as bd_cadence
  from (select (select value #>> '{}' from settings where key = 'bd_cadence') as v) s
) g
cross join lateral (
  select
    case when c.category = 'maintenance' then null
         when c.cadence_override is not null and c.cadence_override_until >= t.today then c.cadence_override
         else g.bd_cadence end as cadence,
    case when c.category = 'maintenance' then null
         when c.cadence_override is not null and c.cadence_override_until >= t.today then 'override'
         else 'global' end as cadence_source
) cd
cross join lateral (
  select
    f.freq                                                       as effective_frequency,
    case when c.category = 'maintenance' then 3 else f.freq end  as touches_needed,
    case when c.category = 'maintenance' then 120 else 365 / f.freq end as cadence_interval_days,
    cd.cadence                                                   as cadence,
    cd.cadence_source                                            as cadence_source
  from (select case when c.category = 'maintenance'
                    then case when c.frequency_per_year >= 1 then c.frequency_per_year else 3 end
                    else bd_cadence_frequency(cd.cadence) end as freq) f
) k
left join lateral (
  select
    max(i.occurred_at) filter (where i.counts_as_touch)                 as last_live_at,
    max(i.occurred_at) filter (where i.kind in ('call', 'voicemail'))   as last_attempt_at,
    max(i.occurred_at) filter (where i.kind in ('call', 'voicemail', 'meeting', 'hosted', 'email', 'sms'))
                                                                        as last_followup_at,
    max(i.occurred_at) filter (where i.counts_as_touch
                                  or (i.kind in ('email', 'sms') and i.direction = 'in'))
                                                                        as last_connection_at,
    count(*) filter (where i.counts_as_touch
                       and bd_date(i.occurred_at) >= make_date(extract(year from t.today)::int, 1, 1)) as touches_this_year
  from interactions i
  where i.contact_id = c.id and bd_date(i.occurred_at) <= t.today
) d on true
left join lateral (
  select count(*) as attempts_since_live
  from interactions i
  where i.contact_id = c.id
    and bd_date(i.occurred_at) <= t.today
    and i.kind in ('call', 'voicemail')
    and not i.counts_as_touch
    and (d.last_live_at is null or i.occurred_at > d.last_live_at)
) a on true;
$bd_sql$;
    insert into bd.schema_migrations (name) values ('011_start_week.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 012_account_stars.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '012_account_stars.sql') then
    execute $bd_sql$
-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates or changes in schema bd.
set local search_path = bd, pg_catalog;

-- 012: Starred accounts (#860, GLOSSARY.md "Starred account"). A salesperson stars a company so that
-- it is on This Week every week, at the top of the Weekly 10, until the star is taken off.
--
--   * companies.starred_by: the salesperson whose star it is (the account's owner when it was
--     starred), or null. A column, not a table of (user, company) pairs: an account has ONE owner, so
--     it carries at most one star, and the Friday build reads one salesperson's stars with
--     `where starred_by = <owner>` (the partial index below). At most five per salesperson is the
--     server's rule (bd/routers/accounts.py), checked under a lock of that user's row.
--   * companies.starred_at: when it was starred; set exactly when starred_by is (the check).
--
-- A merged-away account keeps its star and is never read by the build (merged_into is not null);
-- Undo of the merge brings it back as it was. Taking the star off sets both to null.
--
-- ADDITIVE ONLY: two nullable columns, their check and a partial index; null on every account already
-- there, so every list and view reads as before. It applies to a database holding live rows and keeps
-- every one. grants.sql walks the catalog, so bd_app's privileges need no change.
-- tests/test_bd_migrate_012_account_stars.py.
alter table companies add column if not exists starred_by bigint references users (id);
alter table companies add column if not exists starred_at timestamptz;
alter table companies drop constraint if exists companies_star_has_a_time;
alter table companies add constraint companies_star_has_a_time
  check ((starred_by is null) = (starred_at is null));
create index if not exists companies_starred_by_idx on companies (starred_by) where starred_by is not null;
$bd_sql$;
    insert into bd.schema_migrations (name) values ('012_account_stars.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 013_call_recordings.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '013_call_recordings.sql') then
    execute $bd_sql$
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
$bd_sql$;
    insert into bd.schema_migrations (name) values ('013_call_recordings.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 014_contact_stars.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '014_contact_stars.sql') then
    execute $bd_sql$
-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates or changes in schema bd.
set local search_path = bd, pg_catalog;

-- 014: Starred contacts (#861, GLOSSARY.md "Starred contact"). A salesperson stars the one person at a
-- company to reach first: whenever the company is on This Week, its row leads with them.
--
--   * companies.starred_contact_id: the company's Starred contact, or null. A column on the COMPANY,
--     not a flag on the contact: one per company is then the table's own shape, and starring someone
--     else there moves the star with one update (no second row to clear, nothing to race). A star
--     counts only while that person is still at that company (every reader joins on
--     contacts.company_id), so a person who moves company, or a merge that moves people between
--     accounts, never leaves a stray star counting somewhere else.
--   * on delete set null: a contact erased for good (bd/contacts_service.erase_contact) takes the
--     star with them.
--
-- ADDITIVE ONLY: one nullable column and its foreign key; null on every account already there, so
-- every list and view reads as before. It applies to a database holding live rows and keeps every
-- one. grants.sql walks the catalog, so bd_app's privileges need no change.
-- tests/test_bd_migrate_014_contact_stars.py.
alter table companies add column if not exists starred_contact_id bigint references contacts (id) on delete set null;
$bd_sql$;
    insert into bd.schema_migrations (name) values ('014_contact_stars.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 015_gmail_drafts.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '015_gmail_drafts.sql') then
    execute $bd_sql$
-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates in schema bd.
set local search_path = bd, pg_catalog;

-- 015: Gmail follow-up drafts (GLOSSARY.md "Follow-up email draft"). A salesperson connects their own
-- Gmail once; from a logged call, Claude writes a short follow-up email, the person edits it, and the
-- CRM saves it in THEIR Gmail drafts. Nothing is ever sent from here: the person sends it from Gmail.
--
-- gmail_connections: one row per BD login that has ever connected Gmail, keyed by the login.
--   * gmail_address: the Google account the person connected (the draft's From).
--   * refresh_token_enc: Google's refresh token, encrypted at rest with BD_GMAIL_TOKEN_KEY (Fernet).
--     Never logged, never returned by a route. Null once the connection ends (the check).
--   * scopes: the scopes Google granted, space-separated (gmail.compose and gmail.settings.basic).
--   * connected_at / updated_at: the last Connect, and the last change to the row.
--   * disconnected_at, disconnected_reason: when and why the connection ended: 'disconnected' (the
--     person pressed Disconnect Gmail) or 'expired' (Google refused the token: revoked, expired or
--     the password changed). The page then asks the person to connect again.
--
-- gmail_connect_states: one row per Connect click, so a sign-in state from Google is used ONCE. The
-- state itself is signed and carries the login and the page to return to; this row holds what must
-- not travel in the browser (the PKCE verifier) and the redirect address the code was asked for.
-- The callback deletes the row as it reads it, so a replayed state finds nothing. Rows past
-- expires_at are deleted by the next Connect.
--
-- ADDITIVE ONLY: two new tables, nothing else written or changed; it applies to a database holding
-- live rows and keeps every one. grants.sql walks the catalog, so bd_app gets both (row level
-- security, its policy, select/insert/update/delete) with no change to that file.
-- tests/test_bd_migrate_015_gmail_drafts.py.
create table gmail_connections (
  user_id              bigint primary key references users (id) on delete cascade,
  gmail_address        text not null check (gmail_address = lower(btrim(gmail_address)) and gmail_address like '%@%'),
  refresh_token_enc    text,
  scopes               text not null default '',
  connected_at         timestamptz not null default bd_now(),
  updated_at           timestamptz not null default bd_now(),
  disconnected_at      timestamptz,
  disconnected_reason  text check (disconnected_reason in ('disconnected', 'expired')),
  check ((disconnected_at is null) = (refresh_token_enc is not null)),
  check ((disconnected_at is null) = (disconnected_reason is null))
);

create table gmail_connect_states (
  nonce          text primary key check (length(nonce) between 16 and 128),
  user_id        bigint not null references users (id) on delete cascade,
  code_verifier  text not null,
  redirect_uri   text not null,
  expires_at     timestamptz not null,
  created_at     timestamptz not null default bd_now()
);
create index gmail_connect_states_expires_idx on gmail_connect_states (expires_at);
$bd_sql$;
    insert into bd.schema_migrations (name) values ('015_gmail_drafts.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 016_pace_start.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '016_pace_start.sql') then
    execute $bd_sql$
-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates or changes in schema bd.
set local search_path = bd, pg_catalog;

-- 016: Pace counts from (#941, GLOSSARY.md "Pace counts from"). Each person's pace on This Week counts
-- from their own date: their goal for the year shrinks to their share of the year left, and only
-- touches from that date count. An admin sets it on BD Admin.
--
--   * users.pace_start: the day that person's pace starts counting, or null. Null means January 1.
--     The pace uses it only when it falls in today's Central year (bd/pace.py effective_start,
--     BDCore.paceStart): a date from an earlier year is January 1 again, so on Jan 1 everyone's pace
--     is the full year unless an admin gives them a later date in the new year. A date later than
--     today is kept: nothing is due and nothing counts until it.
--
-- ADDITIVE ONLY: one nullable column, null on every person already there, so every pace reads as it
-- did (from January 1) until a date is set. It applies to a database holding live rows and keeps
-- every one. grants.sql walks the catalog, so bd_app's privileges need no change.
-- tests/test_bd_migrate_016_pace_start.py.
alter table users add column if not exists pace_start date;
$bd_sql$;
    insert into bd.schema_migrations (name) values ('016_pace_start.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 017_gmail_per_person.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '017_gmail_per_person.sql') then
    execute $bd_sql$
-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates or changes in schema bd.
set local search_path = bd, pg_catalog;

-- 017: one Gmail connection per person (#956, spec #955). The Follow-up tab of the project boards
-- (Direct Projects, GC Projects) saves drafts in the person's own Gmail too, and a person there may
-- have no BD login. So a connection, and a Connect click's state, belong to the PERSON: their sign-in
-- email (the tool's Google sign-in). The BD CRM finds a BD login's connection through that login's
-- email, so a salesperson who already connected is connected on the boards as well.
--
--   * gmail_connections.email: the person's sign-in email, lower case. The new key: one connection per
--     person (the primary key). Filled from the BD login's email on every row already there.
--   * gmail_connections.user_id: the BD login, when the person has one; empty for a person with no BD
--     login. Still one connection per BD login (a unique key, where it was the primary key).
--   * gmail_connect_states.email / user_id: the same, for a Connect click.
--   * gmail_email_from_login(): a row written with a BD login and no email gets that login's email.
--     That is what keeps the code before 017 working (it writes the BD login only), so rolling back
--     is going back to that code.
--
-- ROLLBACK LIMIT (known, accepted). A person who connected from a board with no BD login has a row
-- with their email and no BD login. If they are later given a BD login and the code is rolled back
-- to before 017, the old code looks them up by BD login, does not find that row, and its Connect
-- ("on conflict (user_id)") hits this row's email key: their BD Connect fails until the row is tied
-- to the login by hand, after which it works as before:
--   update bd.gmail_connections c set user_id = u.id from bd.users u
--    where c.user_id is null and c.email = lower(btrim(u.email));
-- Everyone who connected in the BD CRM (every row before 017) is unaffected.
--
-- ADDITIVE ONLY: two columns, a trigger, and the BD login key allowed to be empty (its primary key
-- becomes a unique key, so it is still one connection per BD login and the old code's
-- "on conflict (user_id)" still finds it). Nothing is dropped and no row is rewritten but to fill the
-- new email. It applies to a database holding live rows (salespeople's connections) and keeps every
-- one. grants.sql walks the catalog, so bd_app needs no change and the function's search_path is pinned.
-- The old BD login key stays until a later cleanup ticket.
-- tests/test_bd_migrate_017_gmail_per_person.py.

create or replace function gmail_email_from_login() returns trigger
language plpgsql
set search_path = bd, pg_catalog
as $$
begin
  if new.email is null and new.user_id is not null then
    select lower(btrim(u.email)) into new.email from users u where u.id = new.user_id;
  end if;
  return new;
end
$$;

-- ── the connections ─────────────────────────────────────────────────────────────────────────────
alter table gmail_connections add column if not exists email text;
update gmail_connections c set email = lower(btrim(u.email)) from users u where u.id = c.user_id and c.email is null;
create trigger gmail_connections_email
  before insert or update on gmail_connections
  for each row execute function gmail_email_from_login();
alter table gmail_connections alter column email set not null;
alter table gmail_connections add constraint gmail_connections_email_check
  check (email = lower(btrim(email)) and email like '%@%');
alter table gmail_connections drop constraint gmail_connections_pkey;
alter table gmail_connections add constraint gmail_connections_user_id_key unique (user_id);
alter table gmail_connections alter column user_id drop not null;
alter table gmail_connections add constraint gmail_connections_pkey primary key (email);

-- ── the Connect states ──────────────────────────────────────────────────────────────────────────
alter table gmail_connect_states add column if not exists email text;
update gmail_connect_states s set email = lower(btrim(u.email)) from users u where u.id = s.user_id and s.email is null;
create trigger gmail_connect_states_email
  before insert or update on gmail_connect_states
  for each row execute function gmail_email_from_login();
alter table gmail_connect_states alter column email set not null;
alter table gmail_connect_states add constraint gmail_connect_states_email_check
  check (email = lower(btrim(email)) and email like '%@%');
alter table gmail_connect_states alter column user_id drop not null;
$bd_sql$;
    insert into bd.schema_migrations (name) values ('017_gmail_per_person.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 018_find_email.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '018_find_email.sql') then
    execute $bd_sql$
-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates in schema bd.
set local search_path = bd, pg_catalog;

-- 018: Find email (#998, spec #947; GLOSSARY.md "Find email", "Found detail"). A person presses Find
-- email on a contact; the Find email worker (bd/find_email_worker.py) asks the web-only Claude call to
-- look on the public web for the contact's missing email or phone, and keeps what it brings back.
-- Nothing here is ever written onto the contact: a person's Use does that (a later ticket).
--
-- find_runs: one row per press of Find email (or Search again).
--   * started_by: the BD login that pressed it.
--   * state: queued (pressed, waiting for the worker), running (Claude is searching), done, failed.
--     At most ONE open run (queued or running) per contact: the partial unique index below, so a
--     second press while one is open finds the open run instead of starting another search.
--   * failure: a plain sentence a person can read ("The search took too long."), never Claude's
--     reply or an error's text. Set exactly when the run failed. A failed run is never tried again on
--     its own: the person presses Search again.
--   * started_at / finished_at: when the worker took it, and when it ended (done or failed).
--
-- found_details: what a run brought back, one row per email, phone or profile link. The server
-- checked each before storing it (bd/find_email.py): an email has an email's shape, a phone parses
-- the way the CRM parses phones, every link is http or https, and a "found" result with no page is
-- kept as a guess.
--   * kind: email | phone | profile (a link to a page about the person, LinkedIn included).
--   * value: the email (lower case), the phone (E.164) or the link.
--   * source_url: the page it was found on (http or https), or null.
--   * found: true "Found on a page", false "A guess".
--   * reason: Claude's short reason, trimmed and capped.
--   * status: shown, used or not_them; status_by / status_at: who changed it, and when (Use and
--     Not them come with a later ticket; every row starts shown).
--
-- Delete for good (contacts_service.erase_contact) deletes a contact's found details and runs before
-- the contact. The foreign keys have no ON DELETE action, like the other tables a contact owns, so a
-- worker that finishes after the contact was erased fails its write instead of leaving rows behind.
--
-- ADDITIVE ONLY: two new tables, nothing else written or changed; it applies to a database holding
-- live rows and keeps every one. grants.sql walks the catalog, so bd_app gets both (row level
-- security, its policy, select/insert/update/delete) with no change to that file.
-- tests/test_bd_migrate_018_find_email.py.
create table find_runs (
  id           bigint generated by default as identity primary key,
  contact_id   bigint not null references contacts (id),
  started_by   bigint references users (id),
  created_at   timestamptz not null default bd_now(),
  state        text not null default 'queued' check (state in ('queued', 'running', 'done', 'failed')),
  started_at   timestamptz,
  finished_at  timestamptz,
  failure      text check (failure is null or length(failure) between 1 and 200),
  check ((state = 'failed') = (failure is not null)),
  check ((state in ('done', 'failed')) = (finished_at is not null))
);
create unique index find_runs_one_open_idx on find_runs (contact_id) where state in ('queued', 'running');
create index find_runs_contact_idx on find_runs (contact_id, id desc);
create index find_runs_queued_idx on find_runs (id) where state = 'queued';

create table found_details (
  id          bigint generated by default as identity primary key,
  contact_id  bigint not null references contacts (id),
  run_id      bigint not null references find_runs (id),
  kind        text not null check (kind in ('email', 'phone', 'profile')),
  value       text not null check (length(value) between 1 and 2000),
  source_url  text check (source_url is null or (length(source_url) <= 2000 and source_url ~* '^https?://')),
  found       boolean not null,
  reason      text not null default '' check (length(reason) <= 300),
  status      text not null default 'shown' check (status in ('shown', 'used', 'not_them')),
  status_by   bigint references users (id),
  status_at   timestamptz,
  created_at  timestamptz not null default bd_now(),
  check (not found or source_url is not null),
  check (kind <> 'profile' or value ~* '^https?://')
);
create index found_details_contact_idx on found_details (contact_id, id);
create index found_details_run_idx on found_details (run_id);
$bd_sql$;
    insert into bd.schema_migrations (name) values ('018_find_email.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 021_recording_transcript.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '021_recording_transcript.sql') then
    execute $bd_sql$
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
$bd_sql$;
    insert into bd.schema_migrations (name) values ('021_recording_transcript.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 022_task_done_by.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '022_task_done_by.sql') then
    execute $bd_sql$
-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file touches in schema bd.
set local search_path = bd, pg_catalog;

-- 022: who pressed Done (#1011, spec #1009; GLOSSARY.md "Done"). Only Done takes a row off This Week
-- now (logging a call, meeting, email or text leaves it open), so every Done is a person's: the task
-- routes set done_by with done_at on every task of the row (POST /api/bd/tasks/{id}/done), and Undo
-- (reopen) clears both. This Week and the contact page read "Done by <name>".
--
--   * done_by: the BD login who pressed Done, or null. A row closed by a logged call before this ships
--     keeps null: nobody can say who finished it, so the CRM does not guess, and it reads "Done" with
--     its date only. When that login is deleted the Done stays and its name goes (on delete set null).
--
-- ADDITIVE ONLY, so it applies to a database holding live rows and keeps every one: one new nullable
-- column on tasks (001), nothing else is written or changed. grants.sql walks the catalog, so bd_app's
-- grants on the table cover the new column with no change to that file.
-- tests/test_bd_migrate_022_task_done_by.py.
alter table tasks
  add column done_by bigint references users (id) on delete set null;
$bd_sql$;
    insert into bd.schema_migrations (name) values ('022_task_done_by.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 023_potential_contacts.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '023_potential_contacts.sql') then
    execute $bd_sql$
-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates in schema bd.
set local search_path = bd, pg_catalog;

-- 023: Potential BD Contacts' decisions (#1026, spec #1022; GLOSSARY.md "Potential BD Contacts",
-- "Potential BD contact", "Not a BD contact"). The page lists everyone the tool sent a proposal to in
-- the last 90 days who is not in BD yet, one card per PERSON, found by their email address. The people
-- themselves come from the proposal side on every load (bd/sent_proposals.py) and are never stored.
-- What BD stores is what its people did about a person, one row each:
--
-- potential_contacts: one row per person somebody corrected or decided about. AN UNTOUCHED PERSON HAS
-- NO ROW, and an address the page never lists (a bid platform's relay, a no-reply sender, Treadwell's
-- own, a BD login's: bd/potential_contacts.skipped) is never written here.
--   * email: the person, trimmed and lower-cased (bd/potential_contacts.person_key). The key.
--   * state: to_review (only corrected), added (Add to BD made `contact_id`), not_a_bd_contact (set
--     aside for good, until Move back). A decided row says when (`decided_at`) and, when known, who
--     (`decided_by`; an old review's row may not know).
--   * name, company, phone: what a person typed on the card, shown to everyone in place of the
--     proposal's (a typed company is the card's company, source "typed"). Null when nothing was typed;
--     never an empty string.
--   * contact_id: the BD contact Add to BD made, only on an added row. ON DELETE SET NULL, so Delete for
--     good still works on that contact; an added row left pointing at nothing reads as never decided
--     (spec decision 14).
--   * snapshot: the card as it was at the decision, so the Added and Not added tabs read when the
--     proposal side is down: {"name", "company", "proposals": [at most the newest five, each
--     {project_id, project_name, scope_name, pipeline, bid, sent_at, outcome}]}. Never a phone or an
--     email. Null until somebody decides.
--
-- THE COPY (spec decision 6): the old per-project review (candidates, 001) kept a decision per project
-- and email. Every person with an added or ignored row gets ONE row here, by the trimmed, lower-cased
-- email, the latest decision winning (decided_at, else when the old row was made, then the newest row):
-- added -> added with its BD contact, ignored -> not_a_bd_contact. The old rows' name and company were
-- the tool's, not typed, so they go in the snapshot, not the overrides (a phone never goes in a
-- snapshot); the snapshot's proposals are that person's newest five old rows (Direct only: the old
-- review read Direct quotes), sent_at being the old quote date as YYYY-MM-DD and outcome null (the old
-- review never knew it), where a live snapshot will hold a timestamp and Won / Lost / Waiting. An
-- address the page never lists is not copied: the same rule as bd/potential_contacts.person_key and
-- skipped, which tests/test_bd_migrate_023_potential_contacts.py holds to the Python lists. With no
-- decided rows the copy writes nothing.
--
-- ADDITIVE ONLY: one new table and the copy into it; the candidates table is read, never written or
-- dropped (nothing reads it any more). grants.sql walks the catalog, so bd_app gets the table (row
-- level security, its policy, select/insert/update/delete) with no change to that file.
-- tests/test_bd_migrate_023_potential_contacts.py.
create table potential_contacts (
  email        text primary key
                 check (email = lower(btrim(email)) and length(email) <= 254 and email ~ '^.+@[^@]+$'),
  state        text not null default 'to_review' check (state in ('to_review', 'added', 'not_a_bd_contact')),
  name         text check (name is null or length(name) between 1 and 200),
  company      text check (company is null or length(company) between 1 and 200),
  phone        text check (phone is null or length(phone) between 1 and 200),
  contact_id   bigint references contacts (id) on delete set null,
  decided_by   bigint references users (id),
  decided_at   timestamptz,
  snapshot     jsonb check (snapshot is null or jsonb_typeof(snapshot) = 'object'),
  created_at   timestamptz not null default bd_now(),
  updated_at   timestamptz not null default bd_now(),
  check (state = 'to_review' or decided_at is not null),
  check (contact_id is null or state = 'added')
);
create index potential_contacts_contact_idx on potential_contacts (contact_id) where contact_id is not null;

-- ── the copy of the old review's decisions ─────────────────────────────────────────────────────────
with old as (
  select c.*, k.person, substring(k.person from '@([^@]*)$') as domain,
         split_part(substring(k.person from '^(.*)@[^@]*$'), '+', 1) as local_part
    from candidates c cross join lateral (select lower(btrim(c.email)) as person) k
   where c.email is not null
),
listable as (
  select * from old
   where person ~ '^.+@[^@]+$'
     and person !~ '[[:space:]<>,;"()]' and position('[' in person) = 0 and position(']' in person) = 0
     and length(person) <= 254
     and local_part not in ('noreply', 'no-reply', 'donotreply', 'do-not-reply', 'mailer-daemon',
                            'notifications', 'notification')
     and domain <> 'wetreadwell.com'
     and not exists (
       select 1 from unnest(array['buildingconnected.com', 'isqft.com', 'constructconnect.com', 'planhub.com',
                                  'smartbidnet.com', 'procore.com']) as d (root)
        where domain = d.root or right(domain, length(d.root) + 1) = '.' || d.root)
     and not exists (select 1 from users u where lower(btrim(u.email)) = person)
),
decided as (
  select distinct on (person) person, status, contact_id, added_by, coalesce(decided_at, created_at) as decided_at,
         nullif(btrim(contact_name), '') as name, nullif(btrim(company), '') as company
    from listable
   where status in ('added', 'ignored')
   order by person, coalesce(decided_at, created_at) desc, id desc
)
insert into potential_contacts (email, state, contact_id, decided_by, decided_at, snapshot)
select d.person,
       case d.status when 'added' then 'added' else 'not_a_bd_contact' end,
       case d.status when 'added' then d.contact_id end,
       d.added_by,
       d.decided_at,
       jsonb_build_object(
         'name', d.name,
         'company', d.company,
         'proposals', coalesce((
           select jsonb_agg(jsonb_build_object(
                    'project_id', p.project_id, 'project_name', p.project_name, 'scope_name', null,
                    'pipeline', 'direct', 'bid', p.quote_total, 'sent_at', to_char(p.quote_date, 'YYYY-MM-DD'),
                    'outcome', null) order by p.quote_date desc nulls last, p.id desc)
             from (select * from listable l where l.person = d.person
                    order by l.quote_date desc nulls last, l.id desc limit 5) p), '[]'::jsonb))
  from decided d;
$bd_sql$;
    insert into bd.schema_migrations (name) values ('023_potential_contacts.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 024_task_carried.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '024_task_carried.sql') then
    execute $bd_sql$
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
$bd_sql$;
    insert into bd.schema_migrations (name) values ('024_task_carried.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 025_done_before_crm.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '025_done_before_crm.sql') then
    execute $bd_sql$
-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file touches in schema bd.
set local search_path = bd, pg_catalog;

-- 025: Done before the CRM (#1014, spec #1009 P7; GLOSSARY.md "Done before the CRM"). A BD admin sets
-- each person's number on BD Admin, beside their Pace counts from: the companies they finished before
-- they used the CRM (RJ's is 20, the weeks of Nov 23 and Nov 30). The pace on This Week adds it to the
-- companies marked Done, only while the person's Pace counts from date is in today's Central year
-- (bd/pace.py done_before_crm, BDCore.paceBeforeCrm), and the caption says "includes N done before the CRM".
--
--   * users.done_before_crm: a whole number, not null, default 0, never below 0. 0 adds nothing.
--
-- ADDITIVE ONLY: one new column with a constant default, so every person already there reads 0 and
-- every pace reads as it did until an admin sets a number. It applies to a database holding live rows and
-- keeps every one. grants.sql walks the catalog, so bd_app's privileges need no change.
-- tests/test_bd_migrate_025_done_before_crm.py.
alter table users
  add column done_before_crm integer not null default 0
  constraint users_done_before_crm_check check (done_before_crm >= 0);
$bd_sql$;
    insert into bd.schema_migrations (name) values ('025_done_before_crm.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 026_primary_contacts.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '026_primary_contacts.sql') then
    execute $bd_sql$
-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates or changes in schema bd.
set local search_path = bd, pg_catalog;

-- 026: Primary contacts (#1015, spec #1009; GLOSSARY.md "Primary contact"). The person star becomes a
-- flag on the PERSON: an account may have several Primary contacts, and marking one never unmarks
-- another. Whenever the account is on This Week its row leads with the best-scoring of them
-- (bd/weekly.py lead_first, BDCore.leadFirst).
--
--   * contacts.primary_at: when they were marked, or null (not primary). contacts.primary_by: who marked
--     them (set null when that user goes). PUT / DELETE /api/bd/contacts/{id}/primary write both; a
--     company change (PATCH) clears both in the same statement; a merge moves people with their flag.
--   * contacts_summary keeps every column's name, place and type (011's formulas unchanged) and gains
--     ONE column at the END, is_primary, so every reader of the view (serialize.CONTACT_SELECT,
--     weekly.load_owned) has it.
--   * The copy: each companies.starred_contact_id (014, one per company) whose person is still at that
--     company becomes a Primary contact, marked when and by whom their latest contact_starred event says
--     (else now, by nobody). A star on someone who moved counted nowhere and is not copied. Prod had one
--     on 2026-12-15.
--   * companies.starred_contact_id goes inert: nothing reads or writes it after this file. Dropping it
--     is a separate cleanup that needs Hanz's OK (#1021).
--
-- ADDITIVE ONLY: two nullable columns, a foreign key, one update that only fills them, and `create or
-- replace view`, which keeps the view and its grants and may only add a column at the end. It applies to
-- a database holding live rows and keeps every one. grants.sql walks the catalog, so bd_app's privileges
-- need no change. A later migration that re-creates the view must keep this column and 011's formulas.
-- tests/test_bd_migrate_026_primary_contacts.py.
alter table contacts add column if not exists primary_at timestamptz;
alter table contacts add column if not exists primary_by bigint references users (id) on delete set null;

update contacts c
   set primary_at = coalesce(e.at, bd_now()), primary_by = e.actor_id
  from companies co
  left join lateral (
    select ev.at, ev.actor_id from events ev
     where ev.kind = 'contact_starred' and ev.contact_id = co.starred_contact_id
     order by ev.id desc limit 1
  ) e on true
 where co.starred_contact_id = c.id and c.company_id = co.id and c.primary_at is null;

create or replace view contacts_summary with (security_invoker = on) as
select
  c.id,
  c.company_id,
  co.name                         as company_name,
  co.normalized_name              as company_normalized_name,
  c.name,
  c.title,
  c.email,
  c.email_lower,
  c.phone,
  c.phone_e164,
  c.city,
  c.industry,
  c.lead_source,
  c.stage,
  c.category,
  c.account_type,
  c.owner_id,
  ou.name                         as owner_name,
  c.co_owner_id,
  coalesce(cu.name, c.co_owner_name) as co_owner_name,
  k.effective_frequency           as frequency_per_year,
  c.frequency_per_year            as stored_frequency_per_year,
  k.cadence,
  k.cadence_source,
  c.cadence_override,
  c.cadence_override_until,
  c.confirmed,
  c.importance,
  c.next_step,
  c.next_step_date,
  c.promised_date,
  c.last_quote_date,
  c.duplicate_of,
  c.duplicate_reason,
  dc.name                         as duplicate_name,
  dco.name                        as duplicate_company,
  c.source,
  c.tags,
  c.notes,
  c.archived_at,
  c.created_at,
  d.last_live_at,
  d.last_attempt_at,
  d.last_followup_at,
  case when c.category = 'maintenance' then greatest(bd_date(d.last_followup_at) + 120, co.start_week) end
                                  as maintenance_due_date,
  (c.category = 'maintenance'
     and coalesce(co.start_week <= bd_list_week(), true)
     and (d.last_followup_at is null or bd_date(d.last_followup_at) + 120 <= t.today)) as maintenance_due,
  coalesce(a.attempts_since_live, 0)::integer as attempts_since_live,
  coalesce(d.touches_this_year, 0)::integer   as touches_this_year,
  k.effective_frequency,
  k.touches_needed,
  k.cadence_interval_days,
  (bd_date(d.last_live_at) + k.cadence_interval_days) as next_due_date,
  case
    when d.last_live_at is null then 'never'
    when coalesce(d.touches_this_year, 0) >= k.touches_needed then 'complete'
    when bd_date(d.last_live_at) + k.cadence_interval_days < t.today then 'behind'
    else 'on_track'
  end                             as cadence_status,
  t.today                         as as_of,
  d.last_connection_at,
  co.start_week,
  (c.primary_at is not null)     as is_primary
from contacts c
join companies co on co.id = c.company_id
left join users ou on ou.id = c.owner_id
left join users cu on cu.id = c.co_owner_id
left join contacts dc on dc.id = c.duplicate_of
left join companies dco on dco.id = dc.company_id
cross join lateral (select bd_today() as today) t
cross join lateral (
  select case when s.v in ('weekly', 'monthly') then s.v else 'quarterly' end as bd_cadence
  from (select (select value #>> '{}' from settings where key = 'bd_cadence') as v) s
) g
cross join lateral (
  select
    case when c.category = 'maintenance' then null
         when c.cadence_override is not null and c.cadence_override_until >= t.today then c.cadence_override
         else g.bd_cadence end as cadence,
    case when c.category = 'maintenance' then null
         when c.cadence_override is not null and c.cadence_override_until >= t.today then 'override'
         else 'global' end as cadence_source
) cd
cross join lateral (
  select
    f.freq                                                       as effective_frequency,
    case when c.category = 'maintenance' then 3 else f.freq end  as touches_needed,
    case when c.category = 'maintenance' then 120 else 365 / f.freq end as cadence_interval_days,
    cd.cadence                                                   as cadence,
    cd.cadence_source                                            as cadence_source
  from (select case when c.category = 'maintenance'
                    then case when c.frequency_per_year >= 1 then c.frequency_per_year else 3 end
                    else bd_cadence_frequency(cd.cadence) end as freq) f
) k
left join lateral (
  select
    max(i.occurred_at) filter (where i.counts_as_touch)                 as last_live_at,
    max(i.occurred_at) filter (where i.kind in ('call', 'voicemail'))   as last_attempt_at,
    max(i.occurred_at) filter (where i.kind in ('call', 'voicemail', 'meeting', 'hosted', 'email', 'sms'))
                                                                        as last_followup_at,
    max(i.occurred_at) filter (where i.counts_as_touch
                                  or (i.kind in ('email', 'sms') and i.direction = 'in'))
                                                                        as last_connection_at,
    count(*) filter (where i.counts_as_touch
                       and bd_date(i.occurred_at) >= make_date(extract(year from t.today)::int, 1, 1)) as touches_this_year
  from interactions i
  where i.contact_id = c.id and bd_date(i.occurred_at) <= t.today
) d on true
left join lateral (
  select count(*) as attempts_since_live
  from interactions i
  where i.contact_id = c.id
    and bd_date(i.occurred_at) <= t.today
    and i.kind in ('call', 'voicemail')
    and not i.counts_as_touch
    and (d.last_live_at is null or i.occurred_at > d.last_live_at)
) a on true;
$bd_sql$;
    insert into bd.schema_migrations (name) values ('026_primary_contacts.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 027_search_suggestions.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '027_search_suggestions.sql') then
    execute $bd_sql$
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
$bd_sql$;
    insert into bd.schema_migrations (name) values ('027_search_suggestions.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 028_archived_accounts.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '028_archived_accounts.sql') then
    execute $bd_sql$
-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates or changes in schema bd.
set local search_path = bd, pg_catalog;

-- 028: Archived accounts (#1017, spec #1009; GLOSSARY.md "Archived account"). Archive puts a whole
-- COMPANY to sleep, never one person: POST /api/bd/contacts/accounts/{id}/archive (bd/routers/
-- account_archive.py) writes the company's row, and everyone there leaves every list until it is restored.
--
--   * companies.archived_at: when it was archived, or null (not archived). archived_by: who (set null
--     when that user goes). archive_reason: the confirm's optional "Why?" (decided 14), or null.
--   * companies.cadence_from: the Central day of the latest Restore, or null. Restore writes it; the
--     fresh-cadence ticket (#1018) re-creates the view to start the cadence from it.
--   * contacts_summary keeps every column's name, place and type (026's formulas unchanged). Only the
--     archived_at column changes what it reads: the company's archive time instead of the person's, so
--     every reader of the view (serialize.CONTACT_SELECT, weekly.load_owned, the cadence) switches with no
--     code change.
--   * Staging data (prod had 0 archived people on 2026-12-15): a company whose every person was archived
--     becomes an Archived account, archived at the latest of their archive times, by whoever made that
--     latest archive and with its reason (their latest "archived" event). Every other per-person archive
--     is cleared, so those people are live again.
--   * contacts.archived_at goes inert: nothing reads or writes it after this file except the cut-over
--     copy (bd/ops/cutover.py). Dropping it is a separate cleanup that needs Hanz's OK (#1021).
--
-- ADDITIVE ONLY: four nullable columns, a foreign key, updates that only fill the new columns, clear
-- per-person archives of companies that stay live and reopen those people's archive-closed rows, and `create or replace view`, which keeps the view and
-- its grants. It applies to a database holding live rows and keeps every one. grants.sql walks the
-- catalog, so bd_app's privileges need no change. A later migration that re-creates the view must keep
-- this archived_at and 026's is_primary. tests/test_bd_migrate_028_archived_accounts.py.
alter table companies add column if not exists archived_at timestamptz;
alter table companies add column if not exists archived_by bigint references users (id) on delete set null;
alter table companies add column if not exists archive_reason text;
alter table companies add column if not exists cadence_from date;

update companies co
   set archived_at = p.latest,
       archived_by = e.actor_id,
       archive_reason = nullif(btrim(e.detail), '')
  from (select c.company_id, max(c.archived_at) as latest
          from contacts c
         group by c.company_id
        having count(*) = count(c.archived_at)) p
  left join lateral (
    select ev.actor_id, ev.detail from events ev join contacts c2 on c2.id = ev.contact_id
     where ev.kind = 'archived' and c2.company_id = p.company_id
     order by ev.at desc, ev.id desc limit 1
  ) e on true
 where co.id = p.company_id and co.archived_at is null;

-- The old per-person archive snoozed the person's open tasks on EVERY week, with closed_by_archive. For
-- the people cleared below, do what the old Restore did: their rows on this week (Monday of the Central
-- today) and later weeks reopen, an earlier week's stay closed, and the mark comes off all of them, so
-- This Week never reads "Archived" for a company that is not archived. (The old Restore also moved a
-- reopened row onto next week's list when its Friday batch was already built; a migration has no carry,
-- so applied Friday 16:00 to Sunday such a row stays on this week's list, reopened.)
update tasks t
   set status = 'open', snoozed_until = null
  from task_batches b, contacts c, companies co
 where b.id = t.batch_id and c.id = t.contact_id and co.id = c.company_id
   and co.archived_at is null and c.archived_at is not null
   and t.closed_by_archive and t.status = 'snoozed'
   and b.week_start >= bd_today() - (extract(isodow from bd_today())::int - 1);

update tasks t
   set closed_by_archive = false
  from contacts c, companies co
 where c.id = t.contact_id and co.id = c.company_id
   and co.archived_at is null and c.archived_at is not null and t.closed_by_archive;

update contacts c
   set archived_at = null
  from companies co
 where co.id = c.company_id and co.archived_at is null and c.archived_at is not null;

create or replace view contacts_summary with (security_invoker = on) as
select
  c.id,
  c.company_id,
  co.name                         as company_name,
  co.normalized_name              as company_normalized_name,
  c.name,
  c.title,
  c.email,
  c.email_lower,
  c.phone,
  c.phone_e164,
  c.city,
  c.industry,
  c.lead_source,
  c.stage,
  c.category,
  c.account_type,
  c.owner_id,
  ou.name                         as owner_name,
  c.co_owner_id,
  coalesce(cu.name, c.co_owner_name) as co_owner_name,
  k.effective_frequency           as frequency_per_year,
  c.frequency_per_year            as stored_frequency_per_year,
  k.cadence,
  k.cadence_source,
  c.cadence_override,
  c.cadence_override_until,
  c.confirmed,
  c.importance,
  c.next_step,
  c.next_step_date,
  c.promised_date,
  c.last_quote_date,
  c.duplicate_of,
  c.duplicate_reason,
  dc.name                         as duplicate_name,
  dco.name                        as duplicate_company,
  c.source,
  c.tags,
  c.notes,
  co.archived_at                  as archived_at,
  c.created_at,
  d.last_live_at,
  d.last_attempt_at,
  d.last_followup_at,
  case when c.category = 'maintenance' then greatest(bd_date(d.last_followup_at) + 120, co.start_week) end
                                  as maintenance_due_date,
  (c.category = 'maintenance'
     and coalesce(co.start_week <= bd_list_week(), true)
     and (d.last_followup_at is null or bd_date(d.last_followup_at) + 120 <= t.today)) as maintenance_due,
  coalesce(a.attempts_since_live, 0)::integer as attempts_since_live,
  coalesce(d.touches_this_year, 0)::integer   as touches_this_year,
  k.effective_frequency,
  k.touches_needed,
  k.cadence_interval_days,
  (bd_date(d.last_live_at) + k.cadence_interval_days) as next_due_date,
  case
    when d.last_live_at is null then 'never'
    when coalesce(d.touches_this_year, 0) >= k.touches_needed then 'complete'
    when bd_date(d.last_live_at) + k.cadence_interval_days < t.today then 'behind'
    else 'on_track'
  end                             as cadence_status,
  t.today                         as as_of,
  d.last_connection_at,
  co.start_week,
  (c.primary_at is not null)     as is_primary
from contacts c
join companies co on co.id = c.company_id
left join users ou on ou.id = c.owner_id
left join users cu on cu.id = c.co_owner_id
left join contacts dc on dc.id = c.duplicate_of
left join companies dco on dco.id = dc.company_id
cross join lateral (select bd_today() as today) t
cross join lateral (
  select case when s.v in ('weekly', 'monthly') then s.v else 'quarterly' end as bd_cadence
  from (select (select value #>> '{}' from settings where key = 'bd_cadence') as v) s
) g
cross join lateral (
  select
    case when c.category = 'maintenance' then null
         when c.cadence_override is not null and c.cadence_override_until >= t.today then c.cadence_override
         else g.bd_cadence end as cadence,
    case when c.category = 'maintenance' then null
         when c.cadence_override is not null and c.cadence_override_until >= t.today then 'override'
         else 'global' end as cadence_source
) cd
cross join lateral (
  select
    f.freq                                                       as effective_frequency,
    case when c.category = 'maintenance' then 3 else f.freq end  as touches_needed,
    case when c.category = 'maintenance' then 120 else 365 / f.freq end as cadence_interval_days,
    cd.cadence                                                   as cadence,
    cd.cadence_source                                            as cadence_source
  from (select case when c.category = 'maintenance'
                    then case when c.frequency_per_year >= 1 then c.frequency_per_year else 3 end
                    else bd_cadence_frequency(cd.cadence) end as freq) f
) k
left join lateral (
  select
    max(i.occurred_at) filter (where i.counts_as_touch)                 as last_live_at,
    max(i.occurred_at) filter (where i.kind in ('call', 'voicemail'))   as last_attempt_at,
    max(i.occurred_at) filter (where i.kind in ('call', 'voicemail', 'meeting', 'hosted', 'email', 'sms'))
                                                                        as last_followup_at,
    max(i.occurred_at) filter (where i.counts_as_touch
                                  or (i.kind in ('email', 'sms') and i.direction = 'in'))
                                                                        as last_connection_at,
    count(*) filter (where i.counts_as_touch
                       and bd_date(i.occurred_at) >= make_date(extract(year from t.today)::int, 1, 1)) as touches_this_year
  from interactions i
  where i.contact_id = c.id and bd_date(i.occurred_at) <= t.today
) d on true
left join lateral (
  select count(*) as attempts_since_live
  from interactions i
  where i.contact_id = c.id
    and bd_date(i.occurred_at) <= t.today
    and i.kind in ('call', 'voicemail')
    and not i.counts_as_touch
    and (d.last_live_at is null or i.occurred_at > d.last_live_at)
) a on true;
$bd_sql$;
    insert into bd.schema_migrations (name) values ('028_archived_accounts.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 029_fresh_cadence.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '029_fresh_cadence.sql') then
    execute $bd_sql$
-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates or changes in schema bd.
set local search_path = bd, pg_catalog;

-- 029: Fresh cadence from the restore day (#1018, spec #1009 decided 12; GLOSSARY.md "Archived account").
-- Restore (#1017, bd/routers/account_archive.py) stores the Central restore day in companies.cadence_from;
-- this file makes the cadence read it, so a restored company is not overdue the moment it wakes.
--
--   * The CLOCK START of a person who has had a live talk is the later of that talk's Central day and
--     cadence_from. next_due_date (clock start + the interval) and cadence_status ('behind' once that
--     date has passed) count from it. A person never reached stays 'never' with no next due date
--     ("Never contacted" still applies, decided 12).
--   * attempts_since_live counts tries only from cadence_from on, so misses from before the restore day
--     no longer raise the score. (company_facts.py counts a company's misses the same way.)
--   * Maintenance: maintenance_due_date is the LATEST of the last follow-up + 120 days, cadence_from + 120
--     days and the Start week; maintenance_due needs all three to have come (the Start week for the
--     list's week, as in 011). A restored maintenance account is next due 120 days after the restore.
--   * cadence_from is passed through as ONE new column at the end, for the priority score (bd/priority.py)
--     and the API's Contact. Every other column keeps its name, place and type (026's is_primary and
--     028's company archived_at included). A company never restored has cadence_from null: as before.
--   * The page's twin is BDCore.deriveContact / cadenceStart / scoreContact (frontend/bd/js/bd-core.js);
--     tests/test_bd_fresh_cadence.py holds the two together.
--
-- ADDITIVE ONLY: `create or replace view`, which keeps the view and its grants and touches no row. It
-- applies to a database holding live rows. grants.sql walks the catalog, so bd_app's privileges need no
-- change. A later migration that re-creates the view must keep this cadence_from column at its place.
-- That includes #994's new maintenance clock: its view change must take a number above 029, not the
-- reserved 020. The runner applies pending files in name order, so on a database that already has 029,
-- a 020 that re-creates this view without cadence_from is refused ("cannot drop columns from view"),
-- and on a fresh one 020 runs before 028 adds companies.cadence_from. Its maintenance rule must keep
-- the restore day term (co.cadence_from + 120) in maintenance_due_date and maintenance_due.
-- tests/test_bd_migrate_029_fresh_cadence.py.

create or replace view contacts_summary with (security_invoker = on) as
select
  c.id,
  c.company_id,
  co.name                         as company_name,
  co.normalized_name              as company_normalized_name,
  c.name,
  c.title,
  c.email,
  c.email_lower,
  c.phone,
  c.phone_e164,
  c.city,
  c.industry,
  c.lead_source,
  c.stage,
  c.category,
  c.account_type,
  c.owner_id,
  ou.name                         as owner_name,
  c.co_owner_id,
  coalesce(cu.name, c.co_owner_name) as co_owner_name,
  k.effective_frequency           as frequency_per_year,
  c.frequency_per_year            as stored_frequency_per_year,
  k.cadence,
  k.cadence_source,
  c.cadence_override,
  c.cadence_override_until,
  c.confirmed,
  c.importance,
  c.next_step,
  c.next_step_date,
  c.promised_date,
  c.last_quote_date,
  c.duplicate_of,
  c.duplicate_reason,
  dc.name                         as duplicate_name,
  dco.name                        as duplicate_company,
  c.source,
  c.tags,
  c.notes,
  co.archived_at                  as archived_at,
  c.created_at,
  d.last_live_at,
  d.last_attempt_at,
  d.last_followup_at,
  case when c.category = 'maintenance'
       then greatest(bd_date(d.last_followup_at) + 120, co.cadence_from + 120, co.start_week) end
                                  as maintenance_due_date,
  (c.category = 'maintenance'
     and coalesce(co.start_week <= bd_list_week(), true)
     and (co.cadence_from is null or co.cadence_from + 120 <= t.today)
     and (d.last_followup_at is null or bd_date(d.last_followup_at) + 120 <= t.today)) as maintenance_due,
  coalesce(a.attempts_since_live, 0)::integer as attempts_since_live,
  coalesce(d.touches_this_year, 0)::integer   as touches_this_year,
  k.effective_frequency,
  k.touches_needed,
  k.cadence_interval_days,
  (s.clock_start + k.cadence_interval_days) as next_due_date,
  case
    when d.last_live_at is null then 'never'
    when coalesce(d.touches_this_year, 0) >= k.touches_needed then 'complete'
    when s.clock_start + k.cadence_interval_days < t.today then 'behind'
    else 'on_track'
  end                             as cadence_status,
  t.today                         as as_of,
  d.last_connection_at,
  co.start_week,
  (c.primary_at is not null)     as is_primary,
  co.cadence_from                 as cadence_from
from contacts c
join companies co on co.id = c.company_id
left join users ou on ou.id = c.owner_id
left join users cu on cu.id = c.co_owner_id
left join contacts dc on dc.id = c.duplicate_of
left join companies dco on dco.id = dc.company_id
cross join lateral (select bd_today() as today) t
cross join lateral (
  select case when s.v in ('weekly', 'monthly') then s.v else 'quarterly' end as bd_cadence
  from (select (select value #>> '{}' from settings where key = 'bd_cadence') as v) s
) g
cross join lateral (
  select
    case when c.category = 'maintenance' then null
         when c.cadence_override is not null and c.cadence_override_until >= t.today then c.cadence_override
         else g.bd_cadence end as cadence,
    case when c.category = 'maintenance' then null
         when c.cadence_override is not null and c.cadence_override_until >= t.today then 'override'
         else 'global' end as cadence_source
) cd
cross join lateral (
  select
    f.freq                                                       as effective_frequency,
    case when c.category = 'maintenance' then 3 else f.freq end  as touches_needed,
    case when c.category = 'maintenance' then 120 else 365 / f.freq end as cadence_interval_days,
    cd.cadence                                                   as cadence,
    cd.cadence_source                                            as cadence_source
  from (select case when c.category = 'maintenance'
                    then case when c.frequency_per_year >= 1 then c.frequency_per_year else 3 end
                    else bd_cadence_frequency(cd.cadence) end as freq) f
) k
left join lateral (
  select
    max(i.occurred_at) filter (where i.counts_as_touch)                 as last_live_at,
    max(i.occurred_at) filter (where i.kind in ('call', 'voicemail'))   as last_attempt_at,
    max(i.occurred_at) filter (where i.kind in ('call', 'voicemail', 'meeting', 'hosted', 'email', 'sms'))
                                                                        as last_followup_at,
    max(i.occurred_at) filter (where i.counts_as_touch
                                  or (i.kind in ('email', 'sms') and i.direction = 'in'))
                                                                        as last_connection_at,
    count(*) filter (where i.counts_as_touch
                       and bd_date(i.occurred_at) >= make_date(extract(year from t.today)::int, 1, 1)) as touches_this_year
  from interactions i
  where i.contact_id = c.id and bd_date(i.occurred_at) <= t.today
) d on true
left join lateral (
  select count(*) as attempts_since_live
  from interactions i
  where i.contact_id = c.id
    and bd_date(i.occurred_at) <= t.today
    and i.kind in ('call', 'voicemail')
    and not i.counts_as_touch
    and (d.last_live_at is null or i.occurred_at > d.last_live_at)
    and (co.cadence_from is null or bd_date(i.occurred_at) >= co.cadence_from)
) a on true
-- The clock start: the later of the last live talk's Central day and the restore day; null when never reached.
cross join lateral (
  select case when d.last_live_at is not null
              then greatest(bd_date(d.last_live_at), co.cadence_from) end as clock_start
) s;
$bd_sql$;
    insert into bd.schema_migrations (name) values ('029_fresh_cadence.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 030_nightly_search.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '030_nightly_search.sql') then
    execute $bd_sql$
-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file touches in schema bd.
set local search_path = bd, pg_catalog;

-- 030: the Nightly search (#1069, spec #1064; GLOSSARY.md "Nightly search"). The nightly worker
-- (bd/nightly_search.py) queues one automatic Find email run at a time, at most 10 a night, and Find email's
-- worker puts the best result into each still-empty field as an Unconfirmed email or phone (027).
--
--   * find_runs.pressed_at: when a person pressed Find email while this automatic run was open on the contact
--     (settled question 4). The press answers the open run, as any press on an open run does; the run keeps no
--     starter and its automatic mark, so it never counts in the person's limits. Only the fill is skipped: its
--     results stay as found details (the person is watching for them and picks with Use), and the contact's one
--     automatic search is used up. Only ever set on an automatic run (the check below).
--   * find_runs_automatic_created_idx: the night's count ("automatic runs created in this night", at most 10,
--     so a restart never doubles a night) reads automatic runs by created_at.
--
-- ADDITIVE ONLY: one nullable column (every run already there reads null: nobody pressed on it), one check that
-- every existing row passes, one index. It applies to a database holding live rows and keeps every one; no row
-- is rewritten. grants.sql walks the catalog, so bd_app's privileges need no change.
-- tests/test_bd_migrate_030_nightly_search.py.
alter table find_runs
  add column pressed_at timestamptz,
  add constraint find_runs_pressed_automatic_check check (pressed_at is null or automatic);
create index find_runs_automatic_created_idx on find_runs (created_at) where automatic;
$bd_sql$;
    insert into bd.schema_migrations (name) values ('030_nightly_search.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 031_no_answer_emails.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '031_no_answer_emails.sql') then
    execute $bd_sql$
-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates in schema bd.
set local search_path = bd, pg_catalog;

-- 031: the No-answer email (#990, spec #988; GLOSSARY.md "No-answer email", "Unanswered try"). When the
-- Unanswered try that reaches the count is logged at an account, the CRM opens a short email Claude wrote for
-- the contact's owner, who saves it in their own Gmail drafts (bd/no_answer.py). Whether an email is DUE is
-- worked out from the interactions on every read and never stored; only what a person did is kept here:
--
--   * no_answer_emails: one row per email that was shown or saved. The account (company_id), the person it is
--     To (contact_id), the owner it belongs to (owner_id), its kind ('no_answer'; 'header_draft' is the
--     contact header's Draft email that ends a round, #992), the Unanswered try that reached the count
--     (try_interaction_id, a plain id with no foreign key, so it is kept even when that entry is deleted
--     later), the Monday of its week (week_start, Central), when the pop-up was first shown (shown_at, so it
--     opens by itself only once, #991), when it was saved and by whom, and Gmail's draft id.
--   * One SAVED email per company per Monday-to-Sunday week: the partial unique index. The save claims the
--     company's week by writing saved_at BEFORE Google is asked, so a second tab's save hits this index and
--     never makes a second Gmail draft; a Gmail failure gives the claim back.
--   * One row per company and try: the shown mark and the save of one email are the same row.
--   * Deleting a company deletes its rows; deleting the person it was To leaves the row with no person.
--   * settings.no_answer_tries_from: release day, the day this file runs (Central). No entry dated before
--     it ever counts as an Unanswered try, imported workbook history included, so release day brings no
--     flood of emails. The rollout runs this file on release day on each database (prod Supabase and the
--     separate staging Postgres). It is not shown on the BD Admin page (bd/appsettings.py serves only the
--     keys its defaults have). A database that already has the key keeps its value.
--
-- ADDITIVE ONLY: a new table and one new settings row. No existing row is changed or deleted, so a rollback
-- is going back to the old code. grants.sql walks the catalog, so bd_app's privileges need no change.
-- tests/test_bd_migrate_031_no_answer_emails.py.
create table no_answer_emails (
  id                  bigint generated by default as identity primary key,
  company_id          bigint not null references companies (id) on delete cascade,
  contact_id          bigint references contacts (id) on delete set null,
  owner_id            bigint references users (id),
  kind                text not null default 'no_answer' check (kind in ('no_answer', 'header_draft')),
  try_interaction_id  bigint not null,
  week_start          date not null,
  shown_at            timestamptz,
  saved_at            timestamptz,
  saved_by            bigint references users (id),
  gmail_draft_id      text,
  created_at          timestamptz not null default bd_now(),
  constraint no_answer_emails_saved_by_check check (saved_at is null or saved_by is not null),
  constraint no_answer_emails_week_start_check check (extract(isodow from week_start) = 1)
);
create unique index no_answer_emails_one_per_try_idx on no_answer_emails (company_id, try_interaction_id);
create unique index no_answer_emails_one_saved_a_week_idx on no_answer_emails (company_id, week_start)
  where saved_at is not null;
create index no_answer_emails_saved_idx on no_answer_emails (company_id, saved_at desc) where saved_at is not null;

insert into settings (key, value) select 'no_answer_tries_from', to_jsonb(bd_today()::text)
on conflict (key) do nothing;
$bd_sql$;
    insert into bd.schema_migrations (name) values ('031_no_answer_emails.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 032_call_checks.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '032_call_checks.sql') then
    execute $bd_sql$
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
$bd_sql$;
    insert into bd.schema_migrations (name) values ('032_call_checks.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 033_custom_cadence.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '033_custom_cadence.sql') then
    execute $bd_sql$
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
$bd_sql$;
    insert into bd.schema_migrations (name) values ('033_custom_cadence.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 034_nightly_retry.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '034_nightly_retry.sql') then
    execute $bd_sql$
-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file touches in schema bd.
set local search_path = bd, pg_catalog;

-- 034: the Nightly search tries again after 90 days (#1105, spec #1102 S3; GLOSSARY.md "Nightly search").
-- Until now each contact got one finished automatic search, ever, held by 027's partial unique index. The rule is
-- per field now (bd/nightly_search.py): a field that is empty, with no found detail of its kind still shown, is
-- searched again once 90 days have passed since the contact's latest finished automatic search (or since a later
-- Wrong, remove of that field), so a contact can hold more than one finished automatic run.
--
--   * find_runs_one_automatic_idx is dropped. find_runs_one_open_idx (one open search per contact, 018) stays and
--     still stops two looks making two runs.
--   * find_runs.wanted: the fields an automatic run was queued for ("email", "phone"), so the worker asks Claude
--     only for those and the fill fills only those. Null on every run already there (and on a person's run from
--     before #1103): such a run asks for every empty field, as before. Only an automatic run carries it, and it
--     names at least one field.
--
-- ADDITIVE AND SAFE ON A LIVE DATABASE: one index dropped (a rule relaxed, no row touched), one nullable column
-- (every run already there reads null), one check every existing row passes. It keeps every row and rewrites
-- none. grants.sql walks the catalog, so bd_app's privileges need no change. "if exists", so a hand re-run on prod
-- at promotion is harmless. tests/test_bd_migrate_034_nightly_retry.py.
drop index if exists find_runs_one_automatic_idx;

alter table find_runs
  add column wanted text[],
  add constraint find_runs_wanted_check check (
    wanted is null or (automatic and cardinality(wanted) > 0 and wanted <@ array['email', 'phone']::text[]));
$bd_sql$;
    insert into bd.schema_migrations (name) values ('034_nightly_retry.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 035_call_redo.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '035_call_redo.sql') then
    execute $bd_sql$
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
$bd_sql$;
    insert into bd.schema_migrations (name) values ('035_call_redo.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 036_maintenance_clock.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '036_maintenance_clock.sql') then
    execute $bd_sql$
-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates or changes in schema bd.
set local search_path = bd, pg_catalog;

-- 036: Maintenance accounts get the No-answer email after 2 Unanswered tries, and the 120 days run from a
-- Real conversation or the round's email (#994, spec #988: BD auto email 6/7; GLOSSARY.md "Maintenance
-- account", "Maintenance follow-up", "Unanswered try", "No-answer email"). It never takes 019 or 020: those
-- gaps would run before 021 to 035 on a fresh test database but after them on staging and prod.
--
--   * bd_tries_needed(maintenance): the BD Admin setting settings.tries_before_email ("bd" 1, "maintenance"
--     2 by default; bd/appsettings.py holds the same defaults for GET /api/bd/settings). A stored value that
--     is not a whole number from 1 to 5 reads as the default (PUT /api/bd/admin/settings refuses one).
--   * bd_no_answer_release(): settings.no_answer_tries_from (migration 031) as a date, or null when it is
--     missing or not a YYYY-MM-DD date (bd/no_answer.py's old reading: nothing counts then).
--   * bd_no_answer_walk(company): THE one walk over a company's Unanswered tries (bd/no_answer.py reads it
--     for the count; the view below reads it for the clock). It goes through the company's history in time
--     order, from release day on, as events:
--       save     a saved round's email (no_answer_emails: a No-answer email or a header Draft email; a claim
--                still waiting on Google for under 10 minutes counts, bd/no_answer.py SAVED_SQL): the count
--                starts again, the 120 days of the person it went To restart, and the first try after it,
--                when it is an "I sent it" email To that same person, is that email being sent (no try);
--       restore  the company's restore day (companies.cadence_from, #1018): the count starts again, and no
--                try dated before it counts;
--       real     a Real conversation with anyone there (a live talk, a meeting, a hosted event, an email or
--                text they sent us): the count starts again; that person's 120 days restart;
--       try      an Unanswered try (a call nobody answered, a voicemail, an "I sent it" email or text; ours;
--                a Record a Call recording only once confirmed, #993). It counts after a save only when it
--                was LOGGED after it and is dated from the save's second on. At a MAINTENANCE account (any
--                person there in the maintenance category) a maintenance person's try counts only when it
--                is on or after that person's due date at that moment (#994): the latest of their clock +
--                120 days, the restore day + 120 days and the Start week. When the try that reaches the
--                count is an "I sent it" email, it IS the round's email (own): the count starts again and
--                that person's clock moves to it.
--     A save takes its place at the start of its second (a try dated in that second counts after it when it
--     was logged after it). At equal times a restore comes first, then a save, then a try, then a Real
--     conversation (a try at the very moment of a live talk is answered by it). It answers the tries of the current round
--     (counted) and every own round's email (own; current_own for the one the current round started from).
--   * contacts_summary is re-created with ONE new column at the END, maintenance_clock_at: a maintenance
--     person's clock, the LATEST of their last Real conversation, the last saved round's email To them at
--     this company, the last own round's email To them (the walk) and, from before release day only, their
--     last follow-up of any kind but a note (the old rule, so release day brings no flood). Null for a BD
--     contact. maintenance_due_date and maintenance_due now run from it: the latest of the clock + 120 days,
--     the restore day + 120 days and the Start week (029's terms, kept). From release day on, our own
--     voicemails, unanswered calls, emails and texts no longer restart anyone's 120 days. last_followup_at
--     keeps its meaning (the "never followed up first" order and "No follow-up logged yet" read it). Every
--     other column keeps its name, place and type: 026's is_primary, 028's archived_at and 029's
--     cadence_from included.
--   * The page's twin is BDCore.maintenanceClockAt / deriveContact (frontend/bd/js/bd-core.js);
--     tests/test_bd_maintenance_clock.py holds the two together.
--
-- ADDITIVE ONLY: three new functions and `create or replace view`, which keeps the view and its grants and
-- touches no row. It applies to a database holding live rows. grants.sql walks the catalog, so bd_app can
-- run the functions and read the view with no change. Both databases need it (prod Supabase by hand at
-- promotion, and the separate staging Postgres through the regenerated schema_pg.sql). A later migration
-- that re-creates the view must keep maintenance_clock_at at its place.
-- tests/test_bd_migrate_036_maintenance_clock.py.

create or replace function bd_tries_needed(p_maintenance boolean) returns integer
language sql stable
set search_path = bd, pg_catalog
as $$
  select coalesce(
    (select case when jsonb_typeof(s.value -> k.key) = 'number' and (s.value ->> k.key) ~ '^[1-5]$'
                 then (s.value ->> k.key)::integer end
       from settings s where s.key = 'tries_before_email' and jsonb_typeof(s.value) = 'object'),
    case when p_maintenance then 2 else 1 end)
  from (select case when p_maintenance then 'maintenance' else 'bd' end as key) k
$$;

-- No exception block (a subtransaction on every call, and the view calls it once per maintenance row): the
-- shape, the year 0000 and the month's last day are checked before the one cast, which can then never fail.
create or replace function bd_no_answer_release() returns date
language sql stable
set search_path = bd, pg_catalog
as $$
  select case when x.v ~ '^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$' then
    case when substr(x.v, 1, 4) = '0000' then null
         when substr(x.v, 9, 2)::integer > extract(day from make_date(substr(x.v, 1, 4)::integer,
                                                   substr(x.v, 6, 2)::integer, 1) + interval '1 month - 1 day')
           then null
         else x.v::date end
  end
  from (select (select s.value #>> '{}' from settings s where s.key = 'no_answer_tries_from') as v) x
$$;

create or replace function bd_no_answer_walk(p_company_id bigint)
returns table (try_id bigint, person_id bigint, try_at timestamptz, counted boolean, own boolean,
               current_own boolean)
language plpgsql stable
set search_path = bd, pg_catalog
as $$
#variable_conflict use_column
declare
  v_release   date := bd_no_answer_release();
  v_today     date := bd_today();
  v_from      date;
  v_start     date;
  v_maint     boolean;
  v_needed    integer;
  v_clock     jsonb := '{}';        -- maintenance person id -> their clock (null: none yet)
  v_save_at   timestamptz;
  v_save_try  bigint;
  v_armed     boolean := false;     -- the first try after a save may be that email being sent
  v_skip_to   bigint;
  v_round     bigint[] := '{}';
  v_own       bigint[] := '{}';
  v_cur_own   bigint;
  v_key       text;
  v_due       date;
  ev          record;
begin
  if v_release is null then
    return;
  end if;
  select co.cadence_from, co.start_week, coalesce(bool_or(c.category = 'maintenance'), false)
    into v_from, v_start, v_maint
    from companies co left join contacts c on c.company_id = co.id
   where co.id = p_company_id group by co.id;
  if not found then
    return;
  end if;
  v_needed := bd_tries_needed(v_maint);
  if v_maint then
    -- Each maintenance person's clock before release day: their last follow-up of any kind but a note.
    for ev in
      select c.id,
             (select max(i.occurred_at) from interactions i
               where i.contact_id = c.id and i.kind in ('call', 'voicemail', 'meeting', 'hosted', 'email', 'sms')
                 and bd_date(i.occurred_at) < v_release and bd_date(i.occurred_at) <= v_today) as pre
        from contacts c where c.company_id = p_company_id and c.category = 'maintenance'
    loop
      v_clock := v_clock || jsonb_build_object(ev.id::text, ev.pre);
    end loop;
  end if;

  for ev in
    select x.* from (
      select -1 as pri, (v_from::timestamp at time zone 'America/Chicago') as at, null::bigint as iid,
             null::bigint as cid, null::text as kind, null::timestamptz as created_at, null::bigint as save_try,
             null::timestamptz as save_at, 'restore' as what
       where v_from is not null
      union all
      select 0, date_trunc('second', e.saved_at), null, e.contact_id, null, null, e.try_interaction_id, e.saved_at,
             'save'
        from no_answer_emails e
       where e.company_id = p_company_id and e.saved_at is not null
         and (e.gmail_draft_id is not null or e.saved_at > bd_now() - make_interval(mins => 10))
      union all
      select 1, i.occurred_at, i.id, i.contact_id, i.kind, i.created_at, null, null, 'try'
        from interactions i join contacts c on c.id = i.contact_id
       where c.company_id = p_company_id
         and ((i.kind = 'call' and i.outcome = 'no_answer') or i.kind in ('voicemail', 'email', 'sms'))
         and i.direction is distinct from 'in'
         and not exists (select 1 from call_recordings r where r.interaction_id = i.id
                          and r.transcribed_at is null and r.outcome_picked_at is null)
         and bd_date(i.occurred_at) >= v_release and bd_date(i.occurred_at) <= v_today
      union all
      select 2, i.occurred_at, i.id, i.contact_id, i.kind, null, null, null, 'real'
        from interactions i join contacts c on c.id = i.contact_id
       where c.company_id = p_company_id
         and (i.counts_as_touch or (i.kind in ('email', 'sms') and i.direction = 'in'))
         and bd_date(i.occurred_at) <= v_today
    ) x
    order by x.at, x.pri, x.iid nulls first
  loop
    v_key := ev.cid::text;
    if ev.what = 'restore' then
      v_round := '{}';
      v_armed := false;
      v_cur_own := null;
    elsif ev.what = 'save' then
      v_round := '{}';
      v_save_at := ev.save_at;
      v_save_try := ev.save_try;
      v_armed := true;
      v_skip_to := ev.cid;
      v_cur_own := null;
      if ev.cid is not null and v_clock ? v_key then
        v_clock := v_clock || jsonb_build_object(v_key, greatest((v_clock ->> v_key)::timestamptz, ev.save_at));
      end if;
    elsif ev.what = 'real' then
      v_round := '{}';
      v_armed := false;
      v_cur_own := null;
      if v_clock ? v_key then
        v_clock := v_clock || jsonb_build_object(v_key, greatest((v_clock ->> v_key)::timestamptz, ev.at));
      end if;
    else
      -- a try
      if v_from is not null and bd_date(ev.at) < v_from then
        continue;
      end if;
      if v_save_at is not null and not (
           (ev.created_at > v_save_at or (ev.created_at = v_save_at and ev.iid > v_save_try))
           and ev.at >= date_trunc('second', v_save_at)) then
        continue;
      end if;
      if v_armed then
        v_armed := false;
        if ev.kind = 'email' and ev.cid = v_skip_to then
          continue;
        end if;
      end if;
      if v_clock ? v_key then
        v_due := greatest(bd_date((v_clock ->> v_key)::timestamptz) + 120, v_from + 120, v_start);
        if v_due is not null and bd_date(ev.at) < v_due then
          continue;
        end if;
      end if;
      v_round := v_round || ev.iid;
      if cardinality(v_round) = v_needed and ev.kind = 'email' then
        v_own := v_own || ev.iid;
        v_cur_own := ev.iid;
        v_round := '{}';
        if v_clock ? v_key then
          v_clock := v_clock || jsonb_build_object(v_key, greatest((v_clock ->> v_key)::timestamptz, ev.at));
        end if;
      end if;
    end if;
  end loop;

  return query
    select i.id, i.contact_id, i.occurred_at, i.id = any(v_round), i.id = any(v_own),
           i.id is not distinct from v_cur_own
      from interactions i
     where i.id = any(v_round || v_own)
     order by i.occurred_at, i.id;
end
$$;

create or replace view contacts_summary with (security_invoker = on) as
select
  c.id,
  c.company_id,
  co.name                         as company_name,
  co.normalized_name              as company_normalized_name,
  c.name,
  c.title,
  c.email,
  c.email_lower,
  c.phone,
  c.phone_e164,
  c.city,
  c.industry,
  c.lead_source,
  c.stage,
  c.category,
  c.account_type,
  c.owner_id,
  ou.name                         as owner_name,
  c.co_owner_id,
  coalesce(cu.name, c.co_owner_name) as co_owner_name,
  k.effective_frequency           as frequency_per_year,
  c.frequency_per_year            as stored_frequency_per_year,
  k.cadence,
  k.cadence_source,
  c.cadence_override,
  c.cadence_override_until,
  c.confirmed,
  c.importance,
  c.next_step,
  c.next_step_date,
  c.promised_date,
  c.last_quote_date,
  c.duplicate_of,
  c.duplicate_reason,
  dc.name                         as duplicate_name,
  dco.name                        as duplicate_company,
  c.source,
  c.tags,
  c.notes,
  co.archived_at                  as archived_at,
  c.created_at,
  d.last_live_at,
  d.last_attempt_at,
  d.last_followup_at,
  case when c.category = 'maintenance'
       then greatest(bd_date(m.clock_at) + 120, co.cadence_from + 120, co.start_week) end
                                  as maintenance_due_date,
  (c.category = 'maintenance'
     and coalesce(co.start_week <= bd_list_week(), true)
     and (co.cadence_from is null or co.cadence_from + 120 <= t.today)
     and (m.clock_at is null or bd_date(m.clock_at) + 120 <= t.today)) as maintenance_due,
  coalesce(a.attempts_since_live, 0)::integer as attempts_since_live,
  coalesce(d.touches_this_year, 0)::integer   as touches_this_year,
  k.effective_frequency,
  k.touches_needed,
  k.cadence_interval_days,
  (s.clock_start + k.cadence_interval_days) as next_due_date,
  case
    when d.last_live_at is null then 'never'
    when coalesce(d.touches_this_year, 0) >= k.touches_needed then 'complete'
    when s.clock_start + k.cadence_interval_days < t.today then 'behind'
    else 'on_track'
  end                             as cadence_status,
  t.today                         as as_of,
  d.last_connection_at,
  co.start_week,
  (c.primary_at is not null)     as is_primary,
  co.cadence_from                 as cadence_from,
  m.clock_at                      as maintenance_clock_at
from contacts c
join companies co on co.id = c.company_id
left join users ou on ou.id = c.owner_id
left join users cu on cu.id = c.co_owner_id
left join contacts dc on dc.id = c.duplicate_of
left join companies dco on dco.id = dc.company_id
cross join lateral (select bd_today() as today) t
cross join lateral (
  select case when s.v in ('weekly', 'monthly') then s.v else 'quarterly' end as bd_cadence
  from (select (select value #>> '{}' from settings where key = 'bd_cadence') as v) s
) g
cross join lateral (
  select
    case when c.category = 'maintenance' then null
         when c.cadence_override is not null and c.cadence_override_until >= t.today then c.cadence_override
         else g.bd_cadence end as cadence,
    case when c.category = 'maintenance' then null
         when c.cadence_override is not null and c.cadence_override_until >= t.today then 'override'
         else 'global' end as cadence_source
) cd
cross join lateral (
  select
    f.freq                                                       as effective_frequency,
    case when c.category = 'maintenance' then 3 else f.freq end  as touches_needed,
    case when c.category = 'maintenance' then 120 else 365 / f.freq end as cadence_interval_days,
    cd.cadence                                                   as cadence,
    cd.cadence_source                                            as cadence_source
  from (select case when c.category = 'maintenance'
                    then case when c.frequency_per_year >= 1 then c.frequency_per_year else 3 end
                    else bd_cadence_frequency(cd.cadence) end as freq) f
) k
left join lateral (
  select
    max(i.occurred_at) filter (where i.counts_as_touch)                 as last_live_at,
    max(i.occurred_at) filter (where i.kind in ('call', 'voicemail'))   as last_attempt_at,
    max(i.occurred_at) filter (where i.kind in ('call', 'voicemail', 'meeting', 'hosted', 'email', 'sms'))
                                                                        as last_followup_at,
    max(i.occurred_at) filter (where i.counts_as_touch
                                  or (i.kind in ('email', 'sms') and i.direction = 'in'))
                                                                        as last_connection_at,
    count(*) filter (where i.counts_as_touch
                       and bd_date(i.occurred_at) >= make_date(extract(year from t.today)::int, 1, 1)) as touches_this_year
  from interactions i
  where i.contact_id = c.id and bd_date(i.occurred_at) <= t.today
) d on true
left join lateral (
  select count(*) as attempts_since_live
  from interactions i
  where i.contact_id = c.id
    and bd_date(i.occurred_at) <= t.today
    and i.kind in ('call', 'voicemail')
    and not i.counts_as_touch
    and (d.last_live_at is null or i.occurred_at > d.last_live_at)
    and (co.cadence_from is null or bd_date(i.occurred_at) >= co.cadence_from)
) a on true
-- The clock start: the later of the last live talk's Central day and the restore day; null when never reached.
cross join lateral (
  select case when d.last_live_at is not null
              then greatest(bd_date(d.last_live_at), co.cadence_from) end as clock_start
) s
-- The company's own round's emails (#994): {person id: their last own round's email}, from the walk. It reads
-- only the company (and the category, a one-time filter, so a BD row never walks), with no join condition,
-- so the planner can Memoize it per company and walk a company once on a full read of the view rather than
-- once per maintenance person there. A read of one contact still walks only their company.
left join lateral (
  select jsonb_object_agg(x.person_id::text, x.own_at) as own
    from (select w.person_id, max(w.try_at) as own_at
            from bd_no_answer_walk(c.company_id) w
           where w.own and c.category = 'maintenance'
           group by w.person_id) x
) ow on true
-- A maintenance person's clock (#994): the latest of their last Real conversation, the last saved round's
-- email To them here, the last own round's email To them (the walk, above), and before release day only,
-- their last follow-up of any kind but a note.
left join lateral (
  select greatest(
    d.last_connection_at,
    (select max(e.saved_at) from no_answer_emails e
      where e.contact_id = c.id and e.company_id = c.company_id and e.saved_at is not null
        and (e.gmail_draft_id is not null or e.saved_at > bd_now() - make_interval(mins => 10))),
    (select max(i.occurred_at) from interactions i
      where i.contact_id = c.id and i.kind in ('call', 'voicemail', 'meeting', 'hosted', 'email', 'sms')
        and bd_date(i.occurred_at) <= t.today
        and (r.release is null or bd_date(i.occurred_at) < r.release)),
    (ow.own ->> c.id::text)::timestamptz
  ) as clock_at
  from (select bd_no_answer_release() as release) r
  where c.category = 'maintenance'
) m on true;
$bd_sql$;
    insert into bd.schema_migrations (name) values ('036_maintenance_clock.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 037_company_history.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '037_company_history.sql') then
    execute $bd_sql$
-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates in schema bd.
set local search_path = bd, pg_catalog;

-- 037: Company history (#1175, spec #1140). Every logged entry records the account its person was at when it was
-- saved, so a later ticket can show everyone's entries at one account. Nothing on screen changes here.
--
--   * interactions.company_id: not required; deleting the company clears it (the entry is kept).
--   * The two shared draft lines (events 'email_drafted' and 'no_answer_email_drafted') keep the same inside
--     data.company_id (a number).
--   * The database stamps both on insert from the person's company at that moment, so every save path is covered.
--     The person is read FOR SHARE: a save at the same moment as a move waits for it. Updates never restamp.
--   * A draft line that already carries data.company_id keeps it (the cut-over copy copying it back).
--
-- BACKFILL: each entry and draft line gets its person's current company (people moved by hand included), except
-- that a person moved by a merge made before this file and not undone has the lines saved before that merge
-- stamped with the account merged away; through a chain of merges, the earliest merge after the line was saved.
--
-- ADDITIVE: one nullable column, two indexes, two functions, two triggers; only the new column and the new data
-- key are filled on rows already there. No view is re-created. grants.sql walks the catalog.
-- tests/test_bd_migrate_037_company_history.py.
alter table interactions add column company_id bigint references companies (id) on delete set null;
create index interactions_company_idx on interactions (company_id, occurred_at desc);
create index events_draft_company_idx on events ((data->>'company_id'), at desc)
  where kind in ('email_drafted', 'no_answer_email_drafted');

with moves as (
  select e.id, e.at, x.person::bigint as contact_id, co.id as company_id
    from events e
    join companies co on co.id::text = e.data->>'company_id'
    cross join lateral jsonb_array_elements_text(e.data->'contacts') as x(person)
   where e.kind = 'company_merged'
     and not exists (select 1 from events u where u.kind = 'company_merge_undone' and u.data->>'merge_id' = e.id::text)
)
update interactions i
   set company_id = coalesce((select m.company_id from moves m
                               where m.contact_id = i.contact_id and m.at > i.created_at
                               order by m.at, m.id limit 1), c.company_id)
  from contacts c
 where c.id = i.contact_id;

with moves as (
  select e.id, e.at, x.person::bigint as contact_id, co.id as company_id
    from events e
    join companies co on co.id::text = e.data->>'company_id'
    cross join lateral jsonb_array_elements_text(e.data->'contacts') as x(person)
   where e.kind = 'company_merged'
     and not exists (select 1 from events u where u.kind = 'company_merge_undone' and u.data->>'merge_id' = e.id::text)
)
update events d
   set data = d.data || jsonb_build_object('company_id', coalesce(
         (select m.company_id from moves m
           where m.contact_id = d.contact_id and m.at > d.at
           order by m.at, m.id limit 1), c.company_id))
  from contacts c
 where c.id = d.contact_id and d.kind in ('email_drafted', 'no_answer_email_drafted');

create function bd_stamp_interaction_company() returns trigger
language plpgsql
set search_path = bd, pg_catalog
as $$
begin
  select company_id into new.company_id from contacts where id = new.contact_id for share;
  return new;
end
$$;
create trigger interactions_stamp_company before insert on interactions
  for each row execute function bd_stamp_interaction_company();

create function bd_stamp_draft_company() returns trigger
language plpgsql
set search_path = bd, pg_catalog
as $$
declare
  co bigint;
begin
  select company_id into co from contacts where id = new.contact_id for share;
  if co is not null then
    new.data := new.data || jsonb_build_object('company_id', co);
  end if;
  return new;
end
$$;
create trigger events_stamp_company before insert on events
  for each row
  when (new.kind in ('email_drafted', 'no_answer_email_drafted') and new.contact_id is not null
        and not (new.data ? 'company_id'))
  execute function bd_stamp_draft_company();
$bd_sql$;
    insert into bd.schema_migrations (name) values ('037_company_history.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- 038_apollo.sql
do $bd_migration$
begin
  if not exists (select 1 from bd.schema_migrations where name = '038_apollo.sql') then
    execute $bd_sql$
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
$bd_sql$;
    insert into bd.schema_migrations (name) values ('038_apollo.sql');
    execute $bd_sql$
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;
$bd_sql$;
  end if;
end
$bd_migration$;

-- grants.sql, re-applied on every deploy
-- THE PRIVILEGE MODEL OF SCHEMA bd (#802, #805). Not a numbered migration: it is re-applied in
-- full after every run, by backend/bd/migrate.py (inside each migration's transaction and once
-- more at the end) and by the generated BD part of backend/staging/schema_pg.sql. So it is safe to
-- run any number of times, and it covers every object a LATER migration adds without being edited:
-- each step below walks the catalog of schema bd instead of naming objects.
--
-- Every grant or revoke that names a role other than public sits in a block that first checks the
-- role exists: staging has no anon or authenticated roles, and a plain revoke would fail every
-- staging deploy. bd_app itself is made by hand on prod and by the staging schema file on staging;
-- when it is missing, its part is skipped and the runner says so.
--
-- What this leaves:
--   public                          nothing on schema bd or anything in it
--   anon, authenticated, service_role   nothing on schema bd or anything in it (where they exist)
--   bd_app                          USAGE on the schema; select/insert/update/delete on the tables;
--                                   select only on the ledger and on the views; USAGE, SELECT and
--                                   UPDATE on every sequence (UPDATE so the copy tool can set them
--                                   past the highest id); execute on the functions. Nothing else,
--                                   and its search_path is bd, pg_catalog on the login itself.
--   every table                     row level security on, with one policy, bd_app_all, for bd_app
--   every view                      security_invoker on
--   every function                  search_path pinned to bd, pg_catalog

-- ── 1. public: nothing ──────────────────────────────────────────────────────────────────────────
revoke all on schema bd from public;
revoke all on all tables in schema bd from public;
revoke all on all sequences in schema bd from public;
revoke all on all functions in schema bd from public;

-- ── 2. Supabase's API roles: nothing, where they exist ──────────────────────────────────────────
do $bd_grants$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if exists (select 1 from pg_catalog.pg_roles where rolname = r) then
      execute pg_catalog.format('revoke all on schema bd from %I', r);
      execute pg_catalog.format('revoke all on all tables in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all sequences in schema bd from %I', r);
      execute pg_catalog.format('revoke all on all functions in schema bd from %I', r);
    end if;
  end loop;
end
$bd_grants$;

-- ── 3. functions: search_path pinned; views: security_invoker on ───────────────────────────────
do $bd_grants$
declare
  f regprocedure;
  v regclass;
begin
  for f in
    select p.oid::regprocedure from pg_catalog.pg_proc p
     where p.pronamespace = 'bd'::regnamespace
       and not coalesce('search_path=bd, pg_catalog' = any (p.proconfig), false)
  loop
    execute pg_catalog.format('alter function %s set search_path = bd, pg_catalog', f);
  end loop;
  for v in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind = 'v'
       and not coalesce('security_invoker=on' = any (c.reloptions), false)
  loop
    execute pg_catalog.format('alter view %s set (security_invoker = on)', v);
  end loop;
end
$bd_grants$;

-- ── 4. row level security on every table, one policy for bd_app ────────────────────────────────
do $bd_grants$
declare
  t regclass;
  has_app boolean := exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app');
begin
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p')
  loop
    if not (select c.relrowsecurity from pg_catalog.pg_class c where c.oid = t) then
      execute pg_catalog.format('alter table %s enable row level security', t);
    end if;
    if has_app and not exists (select 1 from pg_catalog.pg_policy
                                where polrelid = t and polname = 'bd_app_all') then
      execute pg_catalog.format(
        'create policy bd_app_all on %s as permissive for all to bd_app using (true) with check (true)', t);
    end if;
  end loop;
end
$bd_grants$;

-- ── 5. bd_app: the BD CRM's own login ───────────────────────────────────────────────────────────
do $bd_grants$
declare
  t regclass;
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'bd_app') then
    return;
  end if;
  grant usage on schema bd to bd_app;
  for t in
    select c.oid::regclass from pg_catalog.pg_class c
     where c.relnamespace = 'bd'::regnamespace and c.relkind in ('r', 'p', 'v')
  loop
    if t = 'bd.schema_migrations'::regclass
       or (select c.relkind from pg_catalog.pg_class c where c.oid = t) = 'v' then
      -- The ledger is written only by the admin login, and a view is read-only.
      execute pg_catalog.format('revoke all on %s from bd_app', t);
      execute pg_catalog.format('grant select on %s to bd_app', t);
    else
      execute pg_catalog.format('revoke truncate, references, trigger on %s from bd_app', t);
      execute pg_catalog.format('grant select, insert, update, delete on %s to bd_app', t);
    end if;
  end loop;
  grant usage, select, update on all sequences in schema bd to bd_app;
  grant execute on all functions in schema bd to bd_app;
  -- Only when it is not already so: the setting is cluster-wide, and rewriting it on every run
  -- would make runs against two databases of one server collide.
  if not exists (select 1 from pg_catalog.pg_db_role_setting
                  where setrole = 'bd_app'::regrole and setdatabase = 0
                    and 'search_path=bd, pg_catalog' = any (setconfig)) then
    alter role bd_app set search_path = bd, pg_catalog;
  end if;
end
$bd_grants$;

do $bd_lock$ begin perform pg_advisory_unlock(198967297); end $bd_lock$;
-- <<< BD CRM: end of the generated part <<<
