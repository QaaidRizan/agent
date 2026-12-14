-- Optional visual-builder metadata. Never add manual triggers to app.agent_tools.
-- SQL NULL means no trigger; an unconnected trigger may still be placed on the canvas.
alter table app.agents
  add column manual_run_trigger jsonb,
  add constraint agents_manual_run_trigger_check check (
    manual_run_trigger is null or
    case when jsonb_typeof(manual_run_trigger) = 'object' then
      manual_run_trigger ?& array['connected', 'x', 'y']
      and (manual_run_trigger - array['connected', 'x', 'y']) = '{}'::jsonb
      and jsonb_typeof(manual_run_trigger -> 'connected') = 'boolean'
      and jsonb_typeof(manual_run_trigger -> 'x') = 'number'
      and jsonb_typeof(manual_run_trigger -> 'y') = 'number'
      and (manual_run_trigger -> 'x') between '0'::jsonb and '1100'::jsonb
      and (manual_run_trigger -> 'y') between '0'::jsonb and '950'::jsonb
    else false end
  );

comment on column app.agents.manual_run_trigger is
  'Optional canvas position and connection of the manual run trigger; not an executable tool.';
