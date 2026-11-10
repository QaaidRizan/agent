create index agent_tools_tool_idx on app.agent_tools (tool_id);
create index tools_connection_client_idx on app.tools (connection_id, client_id);
create index runs_agent_client_idx on app.runs (agent_id, client_id);
