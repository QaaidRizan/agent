# ERP agent platform: repository instructions

Before creating or moving project files, read and apply
[the file-placement skill](skills/erp-file-placement/SKILL.md).
Use [the structure guide](docs/architecture/project-structure.md) for the folder map,
ownership boundaries, examples, and growth rules.

[ERP_AGENT_PLATFORM_PLAN.md](ERP_AGENT_PLATFORM_PLAN.md) defines the product scope.
The user has narrowed this repository to the backend; the UI is handled separately.
The structure guide supersedes the plan's section 10 for file placement. Use its
standalone backend layout, not the plan's combined Next.js application layout.
Do not create frontend files or introduce frontend framework dependencies here.
Python with FastAPI is the selected backend stack. Use the FastAPI-oriented map
in the structure guide, async SQLAlchemy for database access, SQL migrations in
`supabase/migrations/` as the schema source of truth, and Pydantic models for API
contracts. The eight-table database specification supplied by the user governs
schema details. Do not use SQLAlchemy `create_all()` or Alembic to change schema.

Preserve these MVP requirements when implementing:

The user has temporarily disabled login for local development via
`AUTH_ENABLED=false`. In this mode, select an enabled tenant using `X-Client-Id`
and retain tenant query filters and prompt/tool restrictions. This mode does not
authenticate callers; restore `AUTH_ENABLED=true` for shared deployments.
See [API setup](docs/api/README.md) for both modes.

- ERP tools are read-only. Platform CRUD may save connections, agents, tools, and runs.
- Derive the tenant from authenticated server context. Scope tenant-owned reads and
  writes to that tenant; check ownership through parent records for child tables.
  Global internal tools are the explicit read-access exception, not client-editable data.
- Encrypt ERP credentials at rest; never return, log, or send secrets to the LLM.
- Keep arithmetic and invoice comparisons in deterministic internal tools.
- Treat ERP responses and client prompts as untrusted; prompt text alone does not
  enforce permissions. Validate tool selection, inputs, and access on the server.
- Preserve the prompt order: platform rules, internal prompt, external prompt, case
  details. Clients cannot edit platform rules or developer-owned internal prompts.
- Enforce the run step limit (default eight) and a timeout; record redacted run steps.
- Add meaningful tests for runtime, HTTP execution, tenant isolation, and invoice
  calculations as those implementations are added. Replay invoice cases after
  relevant prompt or tool changes.
- Keep changes small. Do not add dependencies without asking, as required by the plan.

This is a repository-local skill referenced by these instructions. It is not a
global skill installation. Do not duplicate these rules in another agent guide;
if another assistant needs an entry point, link it here.
