-- Keep trigger functions independent of the caller's search_path.
alter function app.set_updated_at() set search_path = pg_catalog, app, pg_temp;
alter function app.check_agent_tool_scope() set search_path = pg_catalog, app, pg_temp;

-- Trigger functions are invoked by Postgres, not by API roles.
revoke execute on function app.set_updated_at() from public, anon, authenticated;
revoke execute on function app.check_agent_tool_scope() from public, anon, authenticated;
