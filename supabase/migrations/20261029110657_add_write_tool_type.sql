-- Add the enum value in its own migration so PostgreSQL commits it before use.
alter type app.tool_type add value if not exists 'write';
