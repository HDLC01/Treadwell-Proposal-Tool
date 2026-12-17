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
