-- Per-tenant agent choices; provider API keys stay in shared server configuration.
create table app.model_selections (
  id uuid primary key default gen_random_uuid(),
  client_id uuid not null,
  agent_id uuid not null unique,
  provider text not null check (provider in ('gemini','openai','anthropic','deepseek')),
  model text not null check (length(model) between 1 and 120),
  created_by uuid,
  updated_by uuid,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  foreign key (agent_id, client_id) references app.agents(id, client_id) on delete cascade,
  unique (id, agent_id, client_id)
);
create index model_selections_client_idx on app.model_selections(client_id);
create trigger model_selections_updated before update on app.model_selections
  for each row execute function app.set_updated_at();

-- Preserve existing choices; unknown legacy names remain visible on agents until reselected.
insert into app.model_selections (client_id, agent_id, provider, model)
select client_id, id,
  case when model like 'gemini-%' then 'gemini'
       when model like 'claude-%' then 'anthropic'
       when model like 'deepseek-%' then 'deepseek'
       else 'openai' end, model
from app.agents
where model like 'gemini-%' or model like 'claude-%' or model like 'deepseek-%'
   or model like 'gpt-%' or model ~ '^o[1-9]';

-- Runs retain immutable provider/model snapshots when an agent's selection changes later.
alter table app.runs add column provider text
  check (provider in ('gemini','openai','anthropic','deepseek'));
alter table app.runs add column model_selection_id uuid;
alter table app.runs add constraint runs_model_selection_tenant_fk
  foreign key (model_selection_id, agent_id, client_id)
  references app.model_selections(id, agent_id, client_id) on delete restrict;
create index runs_model_selection_idx on app.runs(model_selection_id, agent_id, client_id);
update app.runs set provider = case
  when model like 'gemini-%' then 'gemini'
  when model like 'claude-%' then 'anthropic'
  when model like 'deepseek-%' then 'deepseek'
  when model like 'gpt-%' or model ~ '^o[1-9]' then 'openai'
  else null end;

alter table app.model_selections enable row level security;
revoke all on app.model_selections from public, anon, authenticated;
-- Backend role is the only access path, with explicit client_id predicates.
create trigger model_selections_audit after insert or update or delete on app.model_selections
  for each row execute function app.capture_audit_change();
