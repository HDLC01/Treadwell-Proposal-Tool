-- THE BELL (#969, spec #967): each person's own notifications.
--
-- notification_events   one row per thing that happened, unique on its source key
-- notifications         one row per (event, person): read, emailed; its id only grows
-- notification_cards    one card per (person, subject): unread count, seen up to, dismissed
-- notification_sources  each source's cursor, first-run baseline and health
-- notification_roles    Billing, Company owner, Estimating head, BD, system alerts
-- notification_foremen  the Foreman directory
--
-- backend/notification_store.py is the only writer. The code reads an absent table as "bell not
-- set up" (the bell says so, nothing crashes), so this file can be applied before or after the
-- code is live. Safe to re-run. Prod (Supabase SQL editor) and staging (psql -d treadwell) are
-- separate databases: run it on BOTH, staging before the code merges to staging, prod (with
-- Hanz's go) before it ships to prod.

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

-- Same posture as drafts/events: RLS on, no policies; the proposal tool holds the service-role key.
-- Each table gets its own grant: a blanket grant only covers the tables that existed when it ran.
alter table public.notification_events enable row level security;
alter table public.notifications enable row level security;
alter table public.notification_cards enable row level security;
alter table public.notification_sources enable row level security;
alter table public.notification_roles enable row level security;
alter table public.notification_foremen enable row level security;
grant select, insert, update, delete on public.notification_events to service_role;
grant select, insert, update, delete on public.notifications to service_role;
grant select, insert, update, delete on public.notification_cards to service_role;
grant select, insert, update, delete on public.notification_sources to service_role;
grant select, insert, update, delete on public.notification_roles to service_role;
grant select, insert, update, delete on public.notification_foremen to service_role;

-- PostgREST caches the schema; without this the first bell read errors until the cache refreshes.
-- (Staging needs it; harmless on Supabase.)
notify pgrst, 'reload schema';
