-- Local development and CI only. Creates the two database roles the application uses.
-- The passwords below are development placeholders, never used in any deployed environment.
--
--   goxl_owner : owns the schema; used ONLY by migrations and operational commands
--                (registry sync, platform bootstrap). BYPASSRLS because those commands
--                act across organisations; it never serves requests.
--   goxl_app   : used by the running API and workers. Not an owner, NOBYPASSRLS, so every
--                row-level-security policy applies to it.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'goxl_owner') THEN
    CREATE ROLE goxl_owner LOGIN PASSWORD 'goxl_owner_dev' NOSUPERUSER BYPASSRLS;
  END IF;
  ALTER ROLE goxl_owner BYPASSRLS;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'goxl_app') THEN
    CREATE ROLE goxl_app LOGIN PASSWORD 'goxl_app_dev' NOSUPERUSER NOBYPASSRLS;
  END IF;
END
$$;
