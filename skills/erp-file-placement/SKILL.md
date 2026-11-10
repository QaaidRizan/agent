---
name: erp-file-placement
description: Choose locations for Python and FastAPI backend code, API contracts, database migrations, agent prompts, tests, configuration, and documentation in the ERP AI agent platform. Apply backend module ownership and dependency boundaries when creating or moving files. The UI is maintained separately.
---

# ERP backend file placement

Read [the structure guide](../../docs/architecture/project-structure.md) before
choosing a new location. It is the canonical backend folder map and supersedes
the combined application layout in section 10 of the platform plan. All paths
in the guide are relative to the repository root.

## Workflow

1. Inspect the existing tree, nearest `AGENTS.md`, and similar implementations.
   Extend existing code before adding files. Do not reorganize unrelated work.
2. Identify the responsibility and business owner. Route files as follows:
   - FastAPI startup and router registration: `app/main.py`.
   - Business endpoints, validation, operations, and queries:
     `app/modules/<owner>/`, where the owner is `clients`, `connections`,
     `tools`, `agents`, or `runs`.
   - Agent loop, prompt assembly, and run limits: `app/runtime/`.
   - Shared DB setup/schema, identity, encryption, and LLM integration:
     the matching folder under `app/core/` or `app/db/`.
   - Environment validation: `app/core/config.py`.
   - Database DDL and developer-owned internal tool seeds:
     `supabase/migrations/`. Create migration files with `supabase migration new`.
     Map the resulting schema to SQLAlchemy models; do not generate DDL from models.
   - Unit tests: beside their implementation. Database/component integration:
     `tests/integration/`. Complete API journeys: `tests/api/`.
     Synthetic invoice scenarios: `tests/cases/`.
   - Developer commands: `scripts/`. API documentation: `docs/api/`.
     Architecture, decisions, and operating procedures: the matching `docs/`
     subfolder. Reusable AI workflows: `skills/<skill-name>/SKILL.md`.
3. Keep FastAPI endpoints in `router.py`, Pydantic request/response contracts in
   `schemas.py`, and business operations in `service.py` within the owning module. Small
   services may contain their queries. Add `repository.py` only when separating
   persistence has a concrete benefit; do not generate layers mechanically.
4. Preserve dependency direction: routes may call services and the runtime;
   the runtime may call module services; services may call platform modules.
   Services must not import routes or the runtime. Platform modules must not
   import business modules or the runtime. Pure calculations stay independent
   of HTTP, database, and LLM code.
5. Create only folders needed for the current change. Use the guide's naming
   rules and examples. When moving files, update imports and affected tests;
   avoid duplicate implementations or unnecessary forwarding files.
6. Check ownership, import direction, tenant authorization, and safe API output.
   Run relevant existing checks. Briefly mention a new folder's purpose when
   reporting the change.

## Ambiguous cases

- Keep invoice-specific helpers beside their internal tool. Do not create a
  general `utils/` or `common/` directory for one module's code.
- Client-defined ERP tools and tenant prompts are database records, not source
  files. Developer-owned prompt templates and internal tools belong in code.
- Business queries belong in their owning module; shared async SQLAlchemy
  configuration and base model belong in `app/db/`.
- Internal tool records are inserted by a versioned migration, not `scripts/seed.py`.
- Run-start HTTP handling belongs in `app/modules/runs/router.py`; it calls
  `app/runtime/run_agent.py`. Agent configuration belongs in `app/modules/agents/`.
- This repository is backend-only. Do not create pages, components, styles,
  browser tests, or Next.js-specific server actions and imports.
- This project uses Python and FastAPI. Follow its native conventions; do not
  scaffold TypeScript, Node.js, or alternative backend stacks.
- Add packages, workers, or ERP-specific adapters only for demonstrated needs.

Keep detailed placement examples in the guide rather than duplicating its map.
This skill governs file placement, not extra product scope, dependency
installation, deployments, or bulk migrations.
