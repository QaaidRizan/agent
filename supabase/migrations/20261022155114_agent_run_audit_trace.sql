-- Ordered per-run trace of the exact provider request/response and tool activity.
-- Payloads are credential-redacted and bounded by the application before insertion.
alter table app.runs
  add constraint runs_trace_identity_uq unique (id, agent_id, client_id);

create table app.agent_run_audits (
  id bigint generated always as identity primary key,
  client_id uuid not null,
  agent_id uuid not null,
  run_id uuid not null,
  seq integer not null check (seq > 0),
  event_type text not null check (event_type in (
    'llm_request', 'llm_response', 'tool_call', 'tool_result', 'run_finished'
  )),
  loop_no integer,
  provider text check (provider is null or provider in ('gemini','openai','anthropic','deepseek')),
  model text,
  method text,
  url text,
  tool_id uuid,
  tool_name text,
  request_payload jsonb,
  response_payload jsonb,
  request_truncated boolean not null default false,
  response_truncated boolean not null default false,
  status_code integer check (status_code is null or status_code between 100 and 599),
  duration_ms integer check (duration_ms is null or duration_ms >= 0),
  error text,
  created_at timestamptz not null default clock_timestamp(),
  unique (run_id, seq),
  foreign key (run_id, agent_id, client_id)
    references app.runs(id, agent_id, client_id) on delete cascade
);

create index agent_run_audits_tenant_run_seq_idx
  on app.agent_run_audits(client_id, run_id, seq);

alter table app.agent_run_audits enable row level security;
revoke all on app.agent_run_audits from public, anon, authenticated;
