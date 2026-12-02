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
