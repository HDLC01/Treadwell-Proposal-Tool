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
