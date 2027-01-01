-- Private workspace provisioning. No tenant schema is exposed through the Data API.
CREATE OR REPLACE FUNCTION job_agent_private.ensure_workspace(p_id uuid)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE schema_name text := 'ja_u_' || replace(p_id::text, '-', '');
BEGIN
  EXECUTE format('CREATE SCHEMA IF NOT EXISTS %I AUTHORIZATION job_agent_app', schema_name);
  RETURN schema_name;
END;
$$;
REVOKE ALL ON FUNCTION job_agent_private.ensure_workspace(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION job_agent_private.ensure_workspace(uuid) TO job_agent_app;

CREATE TABLE IF NOT EXISTS job_agent_private.auth_rate_limits (
  key text PRIMARY KEY,
  window_start timestamptz NOT NULL,
  attempts integer NOT NULL CHECK (attempts > 0)
);
ALTER TABLE job_agent_private.auth_rate_limits ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON job_agent_private.auth_rate_limits FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE ON job_agent_private.auth_rate_limits TO job_agent_app;
CREATE POLICY job_agent_rate_limits ON job_agent_private.auth_rate_limits
  TO job_agent_app USING (true) WITH CHECK (true);
