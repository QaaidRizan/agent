# ERP agent platform: FastAPI backend structure

## Scope

This repository contains the Python/FastAPI backend only. The UI is developed
separately and communicates through authenticated HTTP endpoints.

This guide replaces the combined application layout in section 10 of
[ERP_AGENT_PLATFORM_PLAN.md](../../ERP_AGENT_PLATFORM_PLAN.md). Keep the plan's
MVP scope and safety rules, but use this layout for all backend files.

Use one FastAPI application, async SQLAlchemy for database access, Supabase SQL
migrations for schema and internal tool seeds, Pydantic for API contracts and
settings, and pytest for tests. [The database schema spec](../db_schema/ERP_AGENT_PLATFORM_SCHEMA_SPEC.md)
defines the eight tables and their constraints. Supabase Postgres is selected;
the LLM provider remains open.
The user-requested [audit trail](../api/AUDIT_TRAIL.md) adds `app.audit_events`
without changing those original business-table contracts. Audit request context lives
in `app/core/audit.py`, HTTP capture in `app/api/audit.py`, database mapping/session
attribution in `app/db/audit.py`, and read-only history endpoints in `app/modules/audit/`.
The map is
a destination guide, not a scaffolding checklist: add directories only when the
first implementation needs them.

## Folder map

```text
/
|-- AGENTS.md                         # Project invariants and AI entry point
|-- README.md                        # Start, navigate, and check the backend
|-- ERP_AGENT_PLATFORM_PLAN.md        # Product requirements and delivery plan
|-- pyproject.toml                    # Python packages and tool configuration
|-- .env.example                      # Safe variable names and placeholders
|-- .gitignore
|-- skills/
|   `-- erp-file-placement/
|       `-- SKILL.md                  # File-placement instructions for AI
|-- docs/
|   |-- architecture/
|   |   `-- project-structure.md      # This canonical structure guide
|   |-- api/                         # Endpoint contracts and API examples
|   |-- api_spec/                    # Supplied API specification
|   |-- db_schema/                   # Supplied database specification
|   |-- decisions/                   # Significant architecture decisions
|   `-- runbooks/                    # Setup, deployment, recovery procedures
|-- app/
|   |-- __init__.py
|   |-- main.py                      # FastAPI app, middleware, router inclusion
|   |-- api/
|   |   |-- dependencies.py          # Authentication and tenant dependencies
|   |   |-- errors.py                # Consistent HTTP error helpers
|   |   `-- schemas.py               # Shared strict requests and response envelopes
|   |-- core/
|   |   |-- config.py                # Pydantic settings/environment validation
|   |   |-- security.py              # Token verification and trusted context type
|   |   `-- logging.py               # Logging setup and secret redaction
|   |-- db/
|   |   |-- base.py                  # SQLAlchemy declarative base
|   |   |-- models.py                # Imports all mapped tables for metadata
|   |   `-- session.py               # Async engine, session factory, get_db
|   |-- modules/
|   |   |-- auth/                    # Supabase auth proxy and current identity
|   |   |-- clients/                 # Tenant/client account operations
|   |   |-- connections/             # ERP connections and credential storage
|   |   |-- tools/                   # Tool definitions and authorized execution
|   |   |   |-- router.py
|   |   |   |-- schemas.py
|   |   |   |-- service.py
|   |   |   |-- models.py
|   |   |   |-- http_executor.py     # Client-defined, tenant-configured ERP HTTP tools
|   |   |   `-- internal/
|   |   |       |-- compare_invoice_to_po.py
|   |   |       `-- recalculate_invoice_total.py
|   |   |-- agents/                  # Agent configuration and selected tools
|   |   |   |-- router.py
|   |   |   |-- schemas.py
|   |   |   |-- service.py
|   |   |   |-- models.py
|   |   |   `-- prompts/
|   |   |       `-- invoice_investigator.py
|   |   `-- runs/                    # Run endpoints, records, and step logs
|   |       |-- router.py
|   |       |-- schemas.py
|   |       |-- service.py
|   |       `-- models.py
|   |-- runtime/
|   |   |-- run_agent.py             # LLM/tool loop, step limit, timeout
|   |   |-- assemble_prompt.py       # Fixed prompt assembly order
|   |   `-- prompts/
|   |       `-- platform_rules.py    # Locked developer-owned rules
|   `-- integrations/
|       |-- crypto.py                # ERP credential encryption/decryption
|       `-- llm.py                   # Selected LLM SDK adapter/configuration
|-- supabase/
|   `-- migrations/                 # SQL source of truth and internal tool seeds
|-- tests/
|   |-- cases/                       # Synthetic invoice scenario JSON
|   |-- integration/                 # Database and multi-module behavior
|   `-- api/                         # FastAPI HTTP contract tests
`-- scripts/                        # Add only when a developer command is implemented
```

The expanded `tools/` module shows its extra responsibilities. Other modules add
`router.py`, `schemas.py`, `service.py`, and `models.py` only when each is needed.
Do not create empty files so every module looks identical.

## Module responsibilities

| Module | Owns |
| --- | --- |
| `auth` | Supabase sign-up/sign-in, token refresh/sign-out, current identity; no local tables |
| `clients` | Client account records and permitted account operations |
| `connections` | ERP base URLs, connection validation, encrypted credential persistence |
| `tools` | Internal/client tool definitions, access checks, HTTP execution, deterministic calculations |
| `agents` | Agent CRUD, selected tools, developer-owned internal prompts, client-editable external prompts |
| `runs` | Starting runs, run status/results, and run-step persistence/retrieval |

Within a module:

- `router.py` defines `APIRouter` endpoints. It obtains authenticated tenant and
  database session dependencies, validates inputs, calls the service, and maps
  results to HTTP responses. Keep business rules out of endpoints.
- `schemas.py` holds Pydantic request and response models. Return explicit safe
  fields rather than raw SQLAlchemy objects or credentials.
- `service.py` holds business rules, tenant authorization, and queries. Keep
  queries here while small; add `repository.py` only when separating persistence
  makes the module clearer.
- `models.py` holds the module's SQLAlchemy models. `app/db/models.py` imports
  all mapped classes for metadata inspection; migrations remain authoritative.
- Named files such as `http_executor.py` contain a substantial single
  responsibility. Add `types.py` only when Pydantic models or local types do not
  adequately express the contract.

## Dependency direction

```text
main.py -> module routers
module routers -> module services
runs/router.py -> runtime/run_agent.py
runtime -> agents, tools, runs services + integrations/llm.py
module services -> db, core, and integrations
db/core/integrations -> configuration and external libraries
```

Services do not import routers or the runtime. The runtime is independent of
FastAPI so the console demo and API use the exact same execution code.
`runs/service.py` owns persistence; `runs/router.py` calls the runtime to start
a run. This avoids circular imports.

Core, database, and integration modules do not import business modules or the
runtime, except `app/db/models.py`, which explicitly registers mapped tables.
Authentication dependencies in `app/api/dependencies.py` resolve membership
records into the trusted context defined in `app/core/security.py`.
Module-to-module calls use a clear service operation, not private
helpers. Pure invoice calculations do not depend on SQLAlchemy, FastAPI, or the
LLM client. Prefer direct imports over blanket `__init__.py` re-exports.

## Where AI should put a new file

| Task | Destination |
| --- | --- |
| Add connection endpoints | `app/modules/connections/router.py` |
| Define connection request/response models | `app/modules/connections/schemas.py` |
| Save an encrypted ERP connection | `app/modules/connections/service.py` |
| Define the connection database table | `app/modules/connections/models.py` |
| Verify token signatures and claims | `app/core/security.py` |
| Resolve authenticated membership and tenant | `app/api/dependencies.py` |
| Configure async SQLAlchemy sessions | `app/db/session.py` |
| Import all mapped models | `app/db/models.py` |
| Generate a migration | `supabase/migrations/<timestamp>_<description>.sql` |
| Add agent CRUD or prompt permissions | `app/modules/agents/service.py` |
| Manage tenant agent model choices | `app/modules/agents/model_selection.py` |
| Maintain provider/model enums and catalog | `app/core/model_catalog.py` |
| Translate LLM HTTP requests and tool results | `app/integrations/llm.py` |
| Start or inspect a run through HTTP | `app/modules/runs/router.py` |
| Save runs and redacted tool steps | `app/modules/runs/service.py` |
| Change the tool-calling loop or limits | `app/runtime/run_agent.py` |
| Change fixed prompt ordering | `app/runtime/assemble_prompt.py` |
| Change locked platform rules | `app/runtime/prompts/platform_rules.py` |
| Change Invoice Investigator seed prompt | `app/modules/agents/prompts/invoice_investigator.py` |
| Execute a client-defined ERP tool | `app/modules/tools/http_executor.py` |
| Add deterministic invoice arithmetic | `app/modules/tools/internal/recalculate_invoice_total.py` |
| Test invoice arithmetic | `app/modules/tools/internal/test_recalculate_invoice_total.py` |
| Add shared log redaction | `app/core/logging.py` |
| Test tenant isolation | `tests/integration/test_tenant_isolation.py` |
| Test an API journey | `tests/api/test_runs.py` |
| Add a mocked injection scenario | `tests/cases/product_name_injection.json` |
| Add a console demo | `scripts/run_invoice_demo.py` |
| Document an endpoint | `docs/api/runs.md` |
| Add a reusable AI workflow | `skills/<skill-name>/SKILL.md` |

Client-created ERP tool definitions are rows in `tools`; edited external prompts
are stored in `agents.external_prompt`. They are tenant data, not per-client
source files. Developer-owned prompt templates are Python constants or functions.
Internal tool records are inserted by the versioned SQL seed migration.

## Backend boundaries

Resolve `client_id` only from a verified FastAPI dependency such as
`get_current_tenant`, never directly from request data or LLM arguments. Services
enforce tenant scope for reads, writes, and relationship assignments. For
`agent_tools` and `run_steps`, verify ownership through the parent agent/run and
selected tool. Global internal tools are shared reads only, never client-editable.

Temporary local development is the explicit exception: with `AUTH_ENABLED=false`,
`get_ctx` validates the enabled client selected by `X-Client-Id` without a login.
It supplies tenant-admin context and a stable development actor for run records,
while preserving internal-prompt restrictions. This mode offers tenant filtering,
not authenticated tenant isolation. Restore `AUTH_ENABLED=true` for shared use.

Encrypt ERP credentials through `app/integrations/crypto.py` before persistence.
Decrypt only for an authorized ERP request. Never include secrets in API outputs,
LLM messages, run-step records, logs, or fixtures. Use the redaction helper both
when logging and when persisting run steps.

`http_executor.py` owns method allowlisting, destination and input validation,
request timeout, response trimming, and safe errors. `run_agent.py` owns the
overall run timeout and the default eight-step limit. Services enforce the prompt
editing permission boundary; prompts themselves do not enforce access control.

Keep the API independent of the separate UI. FastAPI's OpenAPI output is the
canonical API contract; optionally add concise human examples in `docs/api/`.
Configure CORS and the selected authentication mechanism in `main.py` when HTTP
is implemented. Keep `.env.example` safe, and ignore real environments, virtual
environments, coverage output, logs, and temporary exports.

## Tests and growth rules

- Use pytest. Put focused unit tests beside their implementation with the
  `test_<module>.py` name. Use `tests/integration/` for database/multi-module
  behavior and `tests/api/` for FastAPI HTTP contract tests. Reuse synthetic or
  redacted scenarios from `tests/cases/`; replay relevant cases after prompt or
  tool changes.
- Use `snake_case.py` filenames and functions, PascalCase classes, and the plural
  module names above. Keep `__init__.py` minimal. Avoid catch-all `utils/`,
  `common/`, or root `services/` folders.
- Keep helpers with their owning module until two unrelated modules use the same
  responsibility. Then add a clearly named shared module under `core/`, `db/`,
  or `integrations/` according to ownership.
- Add ERP-specific adapters under `app/modules/tools/connectors/` only when the
  generic executor cannot support an actual integration. Add a worker process
  only when real execution time or scheduling makes it necessary.
- Add write approvals, billing, schedules, workflows, and prompt versioning only
  when that product work is authorized. Keep the MVP as one deployable API.

Maintain the detailed map here, the placement workflow in `SKILL.md`, and the
project-wide invariants in `AGENTS.md`.
