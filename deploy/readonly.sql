-- Read-only login for ACE Tech Support. Run as the database superuser:
--   psql -d <portal database> -v ro_password=... -f readonly.sql
-- Safe to run again. One transaction: it applies completely or not at all.
\set ON_ERROR_STOP on
BEGIN;
SELECT 'CREATE ROLE ace_tech_ro LOGIN' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ace_tech_ro') \gexec
ALTER ROLE ace_tech_ro LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD :'ro_password' CONNECTION LIMIT 3;
ALTER ROLE ace_tech_ro SET default_transaction_read_only = on;
ALTER ROLE ace_tech_ro SET statement_timeout = '15s';
ALTER ROLE ace_tech_ro SET idle_in_transaction_session_timeout = '30s';

SELECT format('GRANT CONNECT ON DATABASE %I TO ace_tech_ro', current_database()) \gexec
GRANT USAGE ON SCHEMA public TO ace_tech_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO ace_tech_ro;

-- Secrets: no access to key and token tables; none to "User" until the column grant below.
SELECT format('REVOKE SELECT ON %s FROM ace_tech_ro', t)
  FROM (VALUES (to_regclass('public."PartnerApiKey"')), (to_regclass('public."UserPushToken"')),
               (to_regclass('public."User"'))) AS v(t)
 WHERE t IS NOT NULL \gexec
-- "User": every column except the password hash.
SELECT format('GRANT SELECT (%s) ON "User" TO ace_tech_ro', string_agg(quote_ident(column_name), ', ' ORDER BY ordinal_position))
  FROM information_schema.columns
 WHERE table_schema = 'public' AND table_name = 'User' AND column_name <> 'passwordHash'
HAVING count(*) > 0 \gexec
COMMIT;
