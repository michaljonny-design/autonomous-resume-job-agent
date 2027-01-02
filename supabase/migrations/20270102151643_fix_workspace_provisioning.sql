-- PostgreSQL requires SET ROLE membership to create a schema owned by another
-- role. Keep ownership with the definer and grant the application only the
-- privileges it needs inside each private workspace.
CREATE OR REPLACE FUNCTION job_agent_private.ensure_workspace(p_id uuid)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
  schema_name text := 'ja_u_' || replace(p_id::text, '-', '');
BEGIN
  IF p_id IS NULL THEN
    RAISE EXCEPTION 'Workspace ID is required';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = schema_name) THEN
    PERFORM pg_advisory_xact_lock(hashtextextended('job_agent_workspace:' || p_id::text, 0));
    IF NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = schema_name) THEN
      EXECUTE format('CREATE SCHEMA %I', schema_name);
      EXECUTE format('REVOKE ALL ON SCHEMA %I FROM PUBLIC', schema_name);
      EXECUTE format('GRANT USAGE, CREATE ON SCHEMA %I TO job_agent_app', schema_name);
    END IF;
  END IF;
  RETURN schema_name;
END;
$$;
REVOKE ALL ON FUNCTION job_agent_private.ensure_workspace(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION job_agent_private.ensure_workspace(uuid) TO job_agent_app;

-- Exercise provisioning with a fresh, empty schema and remove it immediately.
DO $$
DECLARE
  probe_id uuid := gen_random_uuid();
  probe_schema text;
BEGIN
  probe_schema := job_agent_private.ensure_workspace(probe_id);
  IF NOT has_schema_privilege('job_agent_app', probe_schema, 'USAGE')
     OR NOT has_schema_privilege('job_agent_app', probe_schema, 'CREATE')
     OR has_schema_privilege('anon', probe_schema, 'USAGE')
     OR has_schema_privilege('authenticated', probe_schema, 'USAGE') THEN
    RAISE EXCEPTION 'Workspace privilege verification failed';
  END IF;
  EXECUTE format('DROP SCHEMA %I', probe_schema);
END;
$$;
