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
