-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates in schema bd.
set local search_path = bd, pg_catalog;

-- 015: Gmail follow-up drafts (GLOSSARY.md "Follow-up email draft"). A salesperson connects their own
-- Gmail once; from a logged call, Claude writes a short follow-up email, the person edits it, and the
-- CRM saves it in THEIR Gmail drafts. Nothing is ever sent from here: the person sends it from Gmail.
--
-- gmail_connections: one row per BD login that has ever connected Gmail, keyed by the login.
--   * gmail_address: the Google account the person connected (the draft's From).
--   * refresh_token_enc: Google's refresh token, encrypted at rest with BD_GMAIL_TOKEN_KEY (Fernet).
--     Never logged, never returned by a route. Null once the connection ends (the check).
--   * scopes: the scopes Google granted, space-separated (gmail.compose and gmail.settings.basic).
--   * connected_at / updated_at: the last Connect, and the last change to the row.
--   * disconnected_at, disconnected_reason: when and why the connection ended: 'disconnected' (the
--     person pressed Disconnect Gmail) or 'expired' (Google refused the token: revoked, expired or
--     the password changed). The page then asks the person to connect again.
--
-- gmail_connect_states: one row per Connect click, so a sign-in state from Google is used ONCE. The
-- state itself is signed and carries the login and the page to return to; this row holds what must
-- not travel in the browser (the PKCE verifier) and the redirect address the code was asked for.
-- The callback deletes the row as it reads it, so a replayed state finds nothing. Rows past
-- expires_at are deleted by the next Connect.
--
-- ADDITIVE ONLY: two new tables, nothing else written or changed; it applies to a database holding
-- live rows and keeps every one. grants.sql walks the catalog, so bd_app gets both (row level
-- security, its policy, select/insert/update/delete) with no change to that file.
-- tests/test_bd_migrate_015_gmail_drafts.py.
create table gmail_connections (
  user_id              bigint primary key references users (id) on delete cascade,
  gmail_address        text not null check (gmail_address = lower(btrim(gmail_address)) and gmail_address like '%@%'),
  refresh_token_enc    text,
  scopes               text not null default '',
  connected_at         timestamptz not null default bd_now(),
  updated_at           timestamptz not null default bd_now(),
  disconnected_at      timestamptz,
  disconnected_reason  text check (disconnected_reason in ('disconnected', 'expired')),
  check ((disconnected_at is null) = (refresh_token_enc is not null)),
  check ((disconnected_at is null) = (disconnected_reason is null))
);

create table gmail_connect_states (
  nonce          text primary key check (length(nonce) between 16 and 128),
  user_id        bigint not null references users (id) on delete cascade,
  code_verifier  text not null,
  redirect_uri   text not null,
  expires_at     timestamptz not null,
  created_at     timestamptz not null default bd_now()
);
create index gmail_connect_states_expires_idx on gmail_connect_states (expires_at);
