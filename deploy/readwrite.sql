-- Write login for approved data fixes (ACE Tech Support). Run as the database superuser:
--   psql -d <portal database> -v rw_password=... -f readwrite.sql
-- Safe to run again. One transaction. SELECT, UPDATE and INSERT on a fixed list of tables;
-- no DELETE, no structure changes, nothing else.
\set ON_ERROR_STOP on
BEGIN;
SELECT 'CREATE ROLE ace_tech_rw LOGIN' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ace_tech_rw') \gexec
ALTER ROLE ace_tech_rw LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD :'rw_password' CONNECTION LIMIT 2;
ALTER ROLE ace_tech_rw SET statement_timeout = '15s';
ALTER ROLE ace_tech_rw SET lock_timeout = '5s';
ALTER ROLE ace_tech_rw SET idle_in_transaction_session_timeout = '30s';

SELECT format('GRANT CONNECT ON DATABASE %I TO ace_tech_rw', current_database()) \gexec
GRANT USAGE ON SCHEMA public TO ace_tech_rw;
-- Start clean, so a table taken off the list loses its rights when this is run again.
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM ace_tech_rw;
SELECT format('GRANT SELECT, UPDATE, INSERT ON %s TO ace_tech_rw', t)
  FROM (VALUES (to_regclass('public."Customer"')), (to_regclass('public."CustomerSite"')), (to_regclass('public."Equipment"')),
               (to_regclass('public."Ticket"')), (to_regclass('public."AmcContract"')), (to_regclass('public."AmcScheduledVisit"')),
               (to_regclass('public."RegionMapping"'))) AS v(t)
 WHERE t IS NOT NULL \gexec
-- New rows with numeric ids need their counters.
SELECT format('GRANT USAGE ON SEQUENCE %s TO ace_tech_rw', s)
  FROM (SELECT DISTINCT pg_get_serial_sequence(format('%I.%I', table_schema, table_name), column_name) AS s
          FROM information_schema.columns
         WHERE table_schema = 'public'
           AND table_name IN ('Customer', 'CustomerSite', 'Equipment', 'Ticket', 'AmcContract', 'AmcScheduledVisit', 'RegionMapping')) q
 WHERE s IS NOT NULL \gexec
COMMIT;
