alter table app.connections
  drop constraint if exists connections_base_url_check;

alter table app.connections
  add constraint connections_base_url_check check (
    base_url ~ '^https://[^/\s]+(/[^?\s#]*)?$'
    or base_url ~ '^http://(localhost|127\.0\.0\.1|\[::1\])(:[0-9]+)?(/[^?\s#]*)?$'
  );
