-- Allow Groq as a provider for current agent selections, run snapshots, and traces.
alter table app.model_selections
  drop constraint model_selections_provider_check,
  add constraint model_selections_provider_check
    check (provider in ('gemini', 'openai', 'anthropic', 'deepseek', 'groq'));

alter table app.runs
  drop constraint runs_provider_check,
  add constraint runs_provider_check
    check (provider in ('gemini', 'openai', 'anthropic', 'deepseek', 'groq'));

alter table app.agent_run_audits
  drop constraint agent_run_audits_provider_check,
  add constraint agent_run_audits_provider_check
    check (provider is null or provider in ('gemini', 'openai', 'anthropic', 'deepseek', 'groq'));
