-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates or changes in schema bd.
set local search_path = bd, pg_catalog;

-- 014: Starred contacts (#861, GLOSSARY.md "Starred contact"). A salesperson stars the one person at a
-- company to reach first: whenever the company is on This Week, its row leads with them.
--
--   * companies.starred_contact_id: the company's Starred contact, or null. A column on the COMPANY,
--     not a flag on the contact: one per company is then the table's own shape, and starring someone
--     else there moves the star with one update (no second row to clear, nothing to race). A star
--     counts only while that person is still at that company (every reader joins on
--     contacts.company_id), so a person who moves company, or a merge that moves people between
--     accounts, never leaves a stray star counting somewhere else.
--   * on delete set null: a contact erased for good (bd/contacts_service.erase_contact) takes the
--     star with them.
--
-- ADDITIVE ONLY: one nullable column and its foreign key; null on every account already there, so
-- every list and view reads as before. It applies to a database holding live rows and keeps every
-- one. grants.sql walks the catalog, so bd_app's privileges need no change.
-- tests/test_bd_migrate_014_contact_stars.py.
alter table companies add column if not exists starred_contact_id bigint references contacts (id) on delete set null;
