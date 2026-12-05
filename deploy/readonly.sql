-- Read-only login for ACE Tech Support. Run as the database owner/superuser:
--   psql -d <portal database> -v ro_password=... -f readonly.sql
-- Safe to run again (also after new tables are added).
\set ON_ERROR_STOP on
SELECT 'CREATE ROLE ace_tech_ro LOGIN' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ace_tech_ro') \gexec
ALTER ROLE ace_tech_ro LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD :'ro_password' CONNECTION LIMIT 3;
ALTER ROLE ace_tech_ro SET default_transaction_read_only = on;
ALTER ROLE ace_tech_ro SET statement_timeout = '15s';
ALTER ROLE ace_tech_ro SET idle_in_transaction_session_timeout = '30s';

SELECT format('GRANT CONNECT ON DATABASE %I TO ace_tech_ro', current_database()) \gexec
GRANT USAGE ON SCHEMA public TO ace_tech_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO ace_tech_ro;

-- Secrets: no access to key and token tables.
REVOKE SELECT ON "PartnerApiKey", "UserPushToken" FROM ace_tech_ro;
-- "User": every column except the password hash.
REVOKE SELECT ON "User" FROM ace_tech_ro;
SELECT format('GRANT SELECT (%s) ON "User" TO ace_tech_ro', string_agg(quote_ident(column_name), ', ' ORDER BY ordinal_position))
  FROM information_schema.columns
 WHERE table_schema = 'public' AND table_name = 'User' AND column_name <> 'passwordHash' \gexec
