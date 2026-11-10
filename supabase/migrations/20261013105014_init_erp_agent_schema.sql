-- ============ Schema, enums ============
create schema if not exists app;

create type app.member_role as enum ('admin', 'builder', 'viewer');
create type app.tool_scope  as enum ('internal', 'client');
create type app.tool_type   as enum ('read');            -- 'write' added later with approvals
create type app.auth_type   as enum ('api_key_header', 'bearer', 'basic');
create type app.run_status  as enum ('running', 'succeeded', 'failed', 'max_steps', 'timeout');
create type app.step_type   as enum ('llm', 'tool');

-- ============ Helper: updated_at ============
create or replace function app.set_updated_at() returns trigger as $$
begin
  new.updated_at = now();
  return new;
end;
$$ language plpgsql;

-- ============ 1. clients ============
create table app.clients (
  id          uuid primary key default gen_random_uuid(),
  name        text not null check (length(name) between 1 and 120),
  enabled     boolean not null default true,
  created_at  timestamptz not null default now()
);

-- ============ 2. client_members ============
create table app.client_members (
  client_id   uuid not null references app.clients(id) on delete cascade,
  user_id     uuid not null references auth.users(id) on delete cascade,
  role        app.member_role not null default 'viewer',
  created_at  timestamptz not null default now(),
  primary key (client_id, user_id)
);
create index client_members_user_idx on app.client_members (user_id);

-- ============ 3. connections ============
create table app.connections (
  id                 uuid primary key default gen_random_uuid(),
  client_id          uuid not null references app.clients(id) on delete cascade,
  name               text not null check (length(name) between 1 and 80),
  base_url           text not null check (base_url ~ '^https://[^/\s]+'),
  auth_type          app.auth_type not null,
  auth_header_name   text,        -- required for api_key_header (e.g. 'X-API-Key')
  auth_username      text,        -- required for basic
  encrypted_secret   text not null,   -- base64(nonce || ciphertext||tag), see section 6
  secret_key_version int  not null default 1,
  enabled            boolean not null default true,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now(),
  unique (client_id, name),
  unique (id, client_id),                          -- lets tools reference (id, client_id)
  check (auth_type <> 'api_key_header' or auth_header_name is not null),
  check (auth_type <> 'basic'          or auth_username   is not null)
);
create index connections_client_idx on app.connections (client_id);
create trigger connections_updated before update on app.connections
  for each row execute function app.set_updated_at();

-- ============ 4. tools ============
create table app.tools (
  id              uuid primary key default gen_random_uuid(),
  client_id       uuid references app.clients(id) on delete cascade,   -- NULL = internal tool
  scope           app.tool_scope not null,
  type            app.tool_type  not null default 'read',
  name            text not null check (name ~ '^[a-z][a-z0-9_]{2,63}$'),
  description     text not null check (length(description) between 10 and 1000),
  input_schema    jsonb not null check (jsonb_typeof(input_schema) = 'object'),

  -- client tools only
  connection_id   uuid,
  method          text check (method = 'GET'),                         -- MVP: GET only
  url_template    text,        -- e.g. '/api/invoices/{invoiceId}'
  response_fields jsonb not null default '[]'::jsonb
                  check (jsonb_typeof(response_fields) = 'array'),     -- see section 5.2

  -- internal tools only
  handler_key     text,        -- maps to a Python function, e.g. 'compare_invoice_to_po'

  enabled         boolean not null default true,
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now(),

  -- tenant-safe: a tool can only use a connection of the same client
  -- (skipped automatically for internal tools because client_id/connection_id are NULL)
  foreign key (connection_id, client_id) references app.connections (id, client_id),

  check (
    (scope = 'internal'
       and client_id is null and connection_id is null
       and url_template is null and method is null
       and handler_key is not null)
    or
    (scope = 'client'
       and client_id is not null and connection_id is not null
       and url_template is not null and method = 'GET'
       and handler_key is null)
  )
);
create unique index tools_internal_name_uq on app.tools (name) where client_id is null;
create unique index tools_client_name_uq   on app.tools (client_id, name) where client_id is not null;
create index tools_client_idx on app.tools (client_id);
create trigger tools_updated before update on app.tools
  for each row execute function app.set_updated_at();

-- ============ 5. agents ============
create table app.agents (
  id               uuid primary key default gen_random_uuid(),
  client_id        uuid not null references app.clients(id) on delete cascade,
  name             text not null check (length(name) between 1 and 120),
  description      text not null default '',
  model            text not null,                       -- LLM model id
  internal_prompt  text not null default '',            -- written by us (platform admins only)
  external_prompt  text not null default '',            -- written by the client
  max_steps        int  not null default 8   check (max_steps between 1 and 15),
  timeout_seconds  int  not null default 60  check (timeout_seconds between 5 and 300),
  enabled          boolean not null default true,
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now(),
  unique (client_id, name),
  unique (id, client_id)
);
create index agents_client_idx on app.agents (client_id);
create trigger agents_updated before update on app.agents
  for each row execute function app.set_updated_at();

-- ============ 6. agent_tools ============
create table app.agent_tools (
  agent_id  uuid not null references app.agents(id) on delete cascade,
  tool_id   uuid not null references app.tools(id)  on delete restrict,
  primary key (agent_id, tool_id)
);

-- An agent may use internal tools or its own client's tools, never another client's.
create or replace function app.check_agent_tool_scope() returns trigger as $$
declare a_client uuid; t_client uuid;
begin
  select client_id into a_client from app.agents where id = new.agent_id;
  select client_id into t_client from app.tools  where id = new.tool_id;
  if t_client is not null and t_client <> a_client then
    raise exception 'tool % does not belong to the agent''s client', new.tool_id;
  end if;
  return new;
end;
$$ language plpgsql;

create trigger agent_tools_scope before insert or update on app.agent_tools
  for each row execute function app.check_agent_tool_scope();

-- ============ 7. runs ============
create table app.runs (
  id                     uuid primary key default gen_random_uuid(),
  client_id              uuid not null,
  agent_id               uuid not null,
  triggered_by           uuid not null,                 -- auth.users id (no FK: keep history if user is deleted)
  input                  text not null,
  context                jsonb not null default '{}'::jsonb,
  output                 text,
  status                 app.run_status not null default 'running',
  error                  text,
  model                  text not null,                 -- snapshot at run time
  system_prompt_snapshot text not null,                 -- exact assembled prompt (contains internal prompt: hide from client users)
  total_input_tokens     int not null default 0,
  total_output_tokens    int not null default 0,
  started_at             timestamptz not null default now(),
  finished_at            timestamptz,
  foreign key (agent_id, client_id) references app.agents (id, client_id) on delete restrict
);
create index runs_client_started_idx on app.runs (client_id, started_at desc);
create index runs_agent_started_idx  on app.runs (agent_id, started_at desc);
create index runs_running_idx on app.runs (started_at) where status = 'running';

-- ============ 8. run_steps ============
create table app.run_steps (
  id               bigint generated always as identity primary key,
  run_id           uuid not null references app.runs(id) on delete cascade,
  seq              int  not null,           -- 1,2,3... order within the run
  loop_no          int  not null,           -- agent-loop iteration (1..max_steps)
  type             app.step_type not null,
  tool_name        text,                    -- for type = 'tool'
  input            jsonb,
  output           jsonb,
  output_truncated boolean not null default false,
  error            text,
  duration_ms      int,
  input_tokens     int,
  output_tokens    int,
  created_at       timestamptz not null default now(),
  unique (run_id, seq)
);

-- ============ Lock down Supabase API access ============
alter table app.clients        enable row level security;
alter table app.client_members enable row level security;
alter table app.connections    enable row level security;
alter table app.tools          enable row level security;
alter table app.agents         enable row level security;
alter table app.agent_tools    enable row level security;
alter table app.runs           enable row level security;
alter table app.run_steps      enable row level security;
-- No policies on purpose: with RLS on and no policies, the anon and authenticated
-- roles can read and write nothing. All access goes through FastAPI.

revoke all on schema app from anon, authenticated;
revoke all on all tables in schema app from anon, authenticated;
alter default privileges in schema app revoke all on tables from anon, authenticated;
