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
