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
