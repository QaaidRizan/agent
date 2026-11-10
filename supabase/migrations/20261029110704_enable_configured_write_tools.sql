alter table app.tools drop constraint tools_method_check;
alter table app.tools drop constraint tools_check;

alter table app.tools
  add constraint tools_method_check
    check (method in ('GET', 'POST', 'PUT', 'PATCH')),
  add constraint tools_check
    check (
      (scope = 'internal'
         and client_id is null and connection_id is null
         and url_template is null and method is null
         and type = 'read' and handler_key is not null)
      or
      (scope = 'client'
         and client_id is not null and connection_id is not null
         and url_template is not null and method is not null
         and type = case when method = 'GET' then 'read'::app.tool_type
                         else 'write'::app.tool_type end
         and handler_key is null)
    );
