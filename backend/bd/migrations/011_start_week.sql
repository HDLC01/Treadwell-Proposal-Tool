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
