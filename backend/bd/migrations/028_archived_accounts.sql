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
