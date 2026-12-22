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
