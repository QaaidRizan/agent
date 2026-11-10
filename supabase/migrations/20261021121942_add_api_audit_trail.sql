-- Audit extension to the original eight-table MVP. No original columns change.
create table app.audit_events (
  id bigint generated always as identity primary key,
  occurred_at timestamptz not null default clock_timestamp(),
  event_type text not null check (event_type in ('request_started','request_finished','data_change')),
  request_id uuid,
  actor_user_id uuid,
  actor_source text,
  client_id uuid,
  auth_mode text not null check (auth_mode in ('authenticated','development','database')),
  method text,
  route text,
  action text not null,
  resource_type text,
  resource_id text,
  status_code integer check (status_code between 100 and 599),
  outcome text not null,
  duration_ms integer check (duration_ms >= 0),
  peer_ip text,
  before_values jsonb,
  after_values jsonb,
  changed_fields text[] not null default '{}'
);
-- No foreign keys: deleting a user/resource must not delete its audit history.
create index audit_events_client_id_idx on app.audit_events (client_id, id desc);
create index audit_events_request_id_idx on app.audit_events (request_id, id desc);
create index audit_events_occurred_idx on app.audit_events (occurred_at desc);
create index audit_events_resource_idx on app.audit_events (resource_type, resource_id, id desc);
alter table app.audit_events enable row level security;
revoke all on app.audit_events from public, anon, authenticated;
revoke all on sequence app.audit_events_id_seq from public, anon, authenticated;

-- Only explicitly approved scalar metadata is stored verbatim. Everything else,
-- including secrets, prompts, arbitrary JSON, descriptions, and case data, is masked.
create function app.audit_safe_values(payload jsonb) returns jsonb
language plpgsql immutable set search_path = pg_catalog as $$
declare
  result jsonb := '{}'::jsonb;
  item record;
  scalar_text text;
begin
  if payload is null then return null; end if;
  for item in select key, value from jsonb_each(payload) loop
    if item.value = 'null'::jsonb then
      result := result || jsonb_build_object(item.key, null);
    elsif item.key = any(array[
      'id','client_id','user_id','agent_id','tool_id','connection_id','run_id','triggered_by',
      'name','enabled','role','scope','type','auth_type','auth_header_name','base_url',
      'method','url_template','model','max_steps','timeout_seconds','status',
      'seq','loop_no','tool_name','output_truncated','duration_ms','input_tokens','output_tokens',
      'total_input_tokens','total_output_tokens','created_at','updated_at','started_at','finished_at'
    ]) and jsonb_typeof(item.value) in ('string','number','boolean') then
      scalar_text := item.value #>> '{}';
      if length(scalar_text) > 512 then
        result := result || jsonb_build_object(item.key, '[OMITTED: TOO LONG]');
      else
        result := result || jsonb_build_object(item.key, item.value);
      end if;
    else
      result := result || jsonb_build_object(item.key, '[REDACTED]');
    end if;
  end loop;
  return result;
end;
$$;

create function app.capture_audit_change() returns trigger
language plpgsql security definer set search_path = pg_catalog as $$
declare
  previous jsonb;
  current_row jsonb;
  subject jsonb;
  tenant uuid;
  resource text;
  fields text[];
begin
  if tg_op <> 'INSERT' then previous := to_jsonb(old); end if;
  if tg_op <> 'DELETE' then current_row := to_jsonb(new); end if;
  subject := coalesce(current_row, previous);
  select coalesce(array_agg(k order by k), '{}'::text[]) into fields
    from jsonb_object_keys(coalesce(previous, '{}'::jsonb) || coalesce(current_row, '{}'::jsonb)) k
    where (previous -> k) is distinct from (current_row -> k);
  if tg_op = 'UPDATE' and cardinality(fields) = 0 then return new; end if;

  tenant := (subject ->> 'client_id')::uuid;
  resource := subject ->> 'id';
  if tg_table_name = 'clients' then tenant := (subject ->> 'id')::uuid; end if;
  if tg_table_name = 'client_members' then
    resource := (subject ->> 'client_id') || ':' || (subject ->> 'user_id');
  elsif tg_table_name = 'agent_tools' then
    resource := (subject ->> 'agent_id') || ':' || (subject ->> 'tool_id');
    select client_id into tenant from app.agents where id = (subject ->> 'agent_id')::uuid;
  elsif tg_table_name = 'run_steps' then
    select client_id into tenant from app.runs where id = (subject ->> 'run_id')::uuid;
  end if;
  -- Parent may already be gone during a cascade. Only trusted API context is a fallback.
  if tenant is null and tg_table_name in ('agent_tools','run_steps') then
    tenant := nullif(current_setting('app.audit_client_id', true), '')::uuid;
  end if;
  insert into app.audit_events (
    event_type, request_id, actor_user_id, actor_source, client_id, auth_mode,
    method, route, action, resource_type, resource_id, outcome,
    before_values, after_values, changed_fields
  ) values (
    'data_change', nullif(current_setting('app.audit_request_id', true), '')::uuid,
    nullif(current_setting('app.audit_actor_user_id', true), '')::uuid,
    nullif(current_setting('app.audit_actor_source', true), ''), tenant,
    coalesce(nullif(current_setting('app.audit_auth_mode', true), ''), 'database'),
    nullif(current_setting('app.audit_method', true), ''),
    nullif(current_setting('app.audit_route', true), ''),
    lower(tg_op), tg_table_name, resource, 'committed',
    app.audit_safe_values(previous), app.audit_safe_values(current_row), fields
  );
  return null; -- AFTER trigger return value is ignored.
end;
$$;

do $$
declare relation text;
begin
  foreach relation in array array[
    'clients','client_members','connections','tools','agents','agent_tools','runs','run_steps'
  ] loop
    execute format(
      'create trigger %I after insert or update or delete on app.%I '
      'for each row execute function app.capture_audit_change()',
      relation || '_audit', relation
    );
  end loop;
end;
$$;

create function app.reject_audit_mutation() returns trigger
language plpgsql set search_path = pg_catalog as $$
begin
  raise exception 'Audit history is append-only' using errcode = '42501';
end;
$$;
create trigger audit_events_immutable before update or delete on app.audit_events
  for each row execute function app.reject_audit_mutation();
create trigger audit_events_no_truncate before truncate on app.audit_events
  for each statement execute function app.reject_audit_mutation();
revoke all on function app.audit_safe_values(jsonb) from public, anon, authenticated;
revoke all on function app.capture_audit_change() from public, anon, authenticated;
revoke all on function app.reject_audit_mutation() from public, anon, authenticated;
