# ERP AI Agent Platform — Database Schema Spec (MVP)

**Supabase Postgres 15+, accessed from Python (FastAPI + SQLAlchemy async).**

This SQL is the **source of truth**. Put it in `supabase/migrations/` and map it to SQLAlchemy models afterwards.

Companion files: `ERP_AGENT_PLATFORM_PLAN.md`, `ERP_AGENT_PLATFORM_API_SPEC.md`.

---

## 1. Overview

```
auth.users (Supabase)
   │
clients ──< client_members            (who can log in to which client)
   │
   ├──< connections                   (ERP base URL + encrypted credential)
   │        │
   ├──< tools >── connection_id       (client tools use a connection; internal tools don't)
   │      │
   ├──< agents ──< agent_tools >── tools
   │      │
   └──< runs ──< run_steps            (full trace of every agent run)
```

| # | Table (schema `app`) | Purpose |
|---|---|---|
| 1 | `clients` | Tenant (a customer company) |
| 2 | `client_members` | Links Supabase Auth users to a client with a role |
| 3 | `connections` | A client's ERP endpoint and credential |
| 4 | `tools` | Internal tools (`client_id` NULL) and client tools |
| 5 | `agents` | Agent config: model, internal prompt, external prompt, limits |
| 6 | `agent_tools` | Which tools an agent may call |
| 7 | `runs` | One execution of an agent |
| 8 | `run_steps` | Each LLM call and tool call inside a run |

Users live in Supabase Auth (`auth.users`). `user_id` columns store `auth.users.id`.

---

## 2. Conventions

- All tables are in the private schema **`app`** (not `public`).
- Primary keys: `uuid default gen_random_uuid()` (built in; no extension needed). `run_steps` uses an identity bigint.
- Timestamps: `timestamptz`, default `now()`. `updated_at` maintained by trigger.
- Every client-owned row has `client_id`, and **every query filters by it**.
- `tools.name`: `snake_case`, 3–64 chars (the LLM sees this name).
- Never hard-delete anything that has runs. Disable (`enabled = false`) instead.
- Secrets are encrypted in Python before insert; the DB never sees plaintext.

---

## 3. Migration `001_init.sql`

```sql
-- ============ Schema, enums ============
create schema if not exists app;

create type app.member_role as enum ('admin', 'builder', 'viewer');
create type app.tool_scope  as enum ('internal', 'client');
create type app.tool_type   as enum ('read', 'write');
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
  method          text default 'GET'
                  check (method is null or method in ('GET', 'POST', 'PUT', 'PATCH', 'DELETE')),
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
       and url_template is not null
       and (method is null or method in ('GET', 'POST', 'PUT', 'PATCH', 'DELETE'))
       and type = case when coalesce(method, 'GET') = 'GET'
                       then 'read'::app.tool_type else 'write'::app.tool_type end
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
```

> **Do not** add `app` to *Project Settings → API → Exposed schemas* in Supabase. Keeping it private is the first layer of protection; RLS with no policies and the revokes are the second.

---

## 4. Migration `002_seed_internal_tools.sql`

Internal tools are created by **migrations only** (no API in the MVP). Use a migration, not `seed.sql`, because `seed.sql` only runs on local `supabase db reset`, not on remote pushes.

```sql
insert into app.tools (scope, type, name, description, input_schema, handler_key) values
(
  'internal', 'read', 'compare_invoice_to_po',
  'Compare an invoice with its purchase order line by line. Returns differences in product name, quantity, unit price and line total. Use this for every comparison; never compare manually.',
  $${
    "type": "object",
    "properties": {
      "invoice": { "type": "object", "description": "Canonical invoice object (see spec 5.3)" },
      "purchaseOrder": { "type": "object", "description": "Canonical purchase order object (see spec 5.3)" },
      "priceTolerancePercent": { "type": "number", "description": "Allowed unit price difference in percent. Default 0." }
    },
    "required": ["invoice", "purchaseOrder"]
  }$$::jsonb,
  'compare_invoice_to_po'
),
(
  'internal', 'read', 'recalculate_invoice_total',
  'Recalculate an invoice total from its lines, tax and discount and compare it with the stored total. Use this for any invoice arithmetic.',
  $${
    "type": "object",
    "properties": {
      "invoice": { "type": "object", "description": "Canonical invoice object (see spec 5.3)" }
    },
    "required": ["invoice"]
  }$$::jsonb,
  'recalculate_invoice_total'
);
```

Example client tool (normally created through the API/UI; shown as SQL for clarity):

```sql
insert into app.tools (client_id, scope, type, name, description, input_schema,
                       connection_id, method, url_template, response_fields)
values (
  '<client_id>', 'client', 'read', 'get_invoice',
  'Fetch one invoice with its line items by invoice ID.',
  '{"type":"object","properties":{"invoiceId":{"type":"string"}},"required":["invoiceId"]}',
  '<connection_id>', 'GET', '/api/invoices/{invoiceId}',
  '["id","poId","grand_total=total","lines[].name=productName","lines[].qty=quantity","lines[].price=unitPrice","lines[].amount=lineTotal"]'
);
```

---

## 5. JSON Field Specifications

### 5.1 `tools.input_schema`
A **restricted JSON Schema**. The same object is passed to the LLM as the tool's `input_schema`, and arguments are validated against it with the Python `jsonschema` library before any call.

- Root must be `{"type":"object","properties":{...},"required":[...]}`
- Property types allowed: `string`, `number`, `integer`, `boolean`, `object` (internal tools only), `array` of those
- Allowed keywords: `description`, `enum`, `minimum`, `maximum`, `minLength`, `maxLength`, `pattern`, `default`
- Not allowed: `$ref`, `oneOf/anyOf/allOf`, remote references
- For client tools, every `{placeholder}` in `url_template` **must** exist in `properties` and be `required`
- Placeholder values are URL-encoded and must be `string`, `number`, or `integer`

### 5.2 `tools.response_fields` (allow-list plus optional rename)
Array of strings. Only listed fields are kept from the ERP response; everything else is dropped before the LLM sees it.

| Entry | Meaning |
|---|---|
| `"total"` | keep `total` as `total` |
| `"grand_total=total"` | read `grand_total` from the ERP, output as `total` |
| `"lines[].price=unitPrice"` | for every item in `lines`, read `price`, output as `unitPrice` |
| `"customer.name"` | nested path |

Syntax: `sourcePath` or `sourcePath=outputName`. An empty array `[]` means *keep the whole response* (allowed, but the executor still enforces the 256 KB size cap). Mapping to the canonical shapes below is what lets internal tools work across different client ERPs.

### 5.3 Canonical shapes used by internal tools

```jsonc
// Invoice
{
  "id": "INV-1042", "poId": "PO-77", "currency": "USD",
  "lines": [
    { "productId": "P-1", "productName": "Widget A", "quantity": 10, "unitPrice": 5.00, "lineTotal": 50.00 }
  ],
  "subtotal": 50.00, "tax": 5.00, "discount": 0, "total": 55.00
}

// Purchase order
{
  "id": "PO-77", "supplierId": "S-9",
  "lines": [
    { "productId": "P-1", "productName": "Widget A", "quantity": 10, "unitPrice": 4.50 }
  ],
  "total": 45.00
}
```

`compare_invoice_to_po` output:

```jsonc
{
  "matches": false,
  "differences": [
    {
      "type": "unit_price",        // product_name | unit_price | quantity | line_total | missing_line | extra_line
      "lineRef": "P-1",
      "invoiceValue": 5.00,
      "poValue": 4.50,
      "delta": 0.50,
      "deltaPercent": 11.11,
      "withinTolerance": false
    }
  ]
}
```

Lines are matched by `productId` when present, otherwise by normalized `productName` (trim, lowercase, collapse spaces). Use `decimal.Decimal` for all money math in Python, never `float`.

`recalculate_invoice_total` output:

```jsonc
{
  "calculatedSubtotal": 50.00, "calculatedTotal": 55.00,
  "storedTotal": 57.00, "difference": 2.00,
  "lineErrors": [ { "lineRef": "P-1", "expected": 50.00, "stored": 50.00 } ]
}
```

### 5.4 `run_steps.input` / `output`

| `type` | `input` | `output` |
|---|---|---|
| `llm` | `{ "messageCount": 3, "toolNames": ["get_invoice", "..."] }` | `{ "text": "...", "toolCalls": [{ "id": "...", "name": "get_invoice", "arguments": {} }], "stopReason": "tool_use" }` |
| `tool` | tool arguments exactly as sent | trimmed tool result (or `null` on error) |

Rules: outputs larger than **64 KB** are truncated and `output_truncated = true`. Credentials are never stored in any step.

---

## 6. Secret Encryption Spec (Python)

- Algorithm: **AES-256-GCM** via the `cryptography` package
- Key: 32 random bytes, base64 in env `SECRET_ENCRYPTION_KEY_V1` (later: Supabase Vault or a cloud KMS)
- Stored format: `base64( nonce(12 bytes) || ciphertext || authTag(16 bytes) )`
- `secret_key_version` supports rotation: decrypt with the row's version, re-encrypt with the newest
- Decrypt only inside the HTTP executor, just before the call. Never log it, return it from any API, or send it to the LLM
- API responses show `"has_secret": true` only

```python
import os, base64
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

KEYS = {1: base64.b64decode(os.environ["SECRET_ENCRYPTION_KEY_V1"])}   # 32 bytes

def encrypt(plain: str, version: int = 1) -> str:
    nonce = os.urandom(12)
    ct = AESGCM(KEYS[version]).encrypt(nonce, plain.encode(), None)     # ciphertext || tag
    return base64.b64encode(nonce + ct).decode()

def decrypt(blob: str, version: int) -> str:
    raw = base64.b64decode(blob)
    return AESGCM(KEYS[version]).decrypt(raw[:12], raw[12:], None).decode()
```

---

## 7. Tenant Isolation Rules

The backend connects to Postgres with a privileged role that **bypasses RLS**, so isolation is enforced in code and by constraints:

1. Every query on `connections`, `tools` (client scope), `agents`, `runs`, `run_steps` includes `client_id = :client_id`. Put this in client-scoped repository helpers so a query cannot be written without it:
   ```python
   async def get_agent(session, client_id: UUID, agent_id: UUID):
       return await session.scalar(
           select(Agent).where(Agent.id == agent_id, Agent.client_id == client_id))
   ```
2. `client_id` comes from the **verified JWT + `client_members` lookup**, never from the request body or URL.
3. Composite foreign keys ensure a tool's connection, and a run's agent, belong to the same client.
4. The `agent_tools` trigger blocks attaching another client's tools.
5. A "not found" response is returned for rows of other clients (never reveal they exist).
6. Add tests: user of client A requesting client B's connection, tool, agent, and run must get 404.
7. Later hardening: connect with a non-bypass role and add RLS policies using `set_config('app.client_id', …)` per request.

---

## 8. Visibility Rules for Prompts

| Field | Platform admin | Client admin/builder/viewer |
|---|---|---|
| `agents.internal_prompt` | read + write | **hidden** (omitted from responses) |
| `agents.external_prompt` | read + write | read + write (viewer: read only) |
| `runs.system_prompt_snapshot` | read | **hidden** |

`platform_admin` is a flag in the user's Supabase `app_metadata` (set only with the service role, never by the user).

---

## 9. SQLAlchemy Mapping Notes

- Declare `__table_args__ = {"schema": "app"}` on every model.
- JSONB columns → `sqlalchemy.dialects.postgresql.JSONB`.
- Postgres enums → `sqlalchemy.Enum(..., name="run_status", schema="app", create_type=False)` (migrations create them, not SQLAlchemy).
- Use the Supabase **pooler** connection string with `asyncpg`; with the transaction pooler, disable prepared-statement caching (`connect_args={"statement_cache_size": 0}`).
- Do **not** use `Base.metadata.create_all()`; schema changes go through `supabase/migrations`.

---

## 10. Migration Order

1. `001_init.sql` — schema, enums, tables, triggers, RLS lockdown
2. `002_seed_internal_tools.sql` — internal tools

Workflow: `supabase migration new <name>` → edit SQL → `supabase db reset` (local) → `supabase db push` (remote).

---

## 11. Later Changes (not in MVP)

- Approval workflows for write tools
- `app.agent_prompt_versions` for prompt history and rollback
- `app.triggers` (webhook/schedule) and `app.usage_records` for billing
- Run retention job (e.g. delete `run_steps` older than 90 days)
- Supabase Vault for connection secrets; RLS policies with a non-bypass role
