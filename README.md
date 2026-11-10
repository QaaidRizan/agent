# ERP Agent Platform backend

FastAPI backend for tenant accounts, ERP connections, tools, agents, and runs.
The frontend is maintained separately.

Authentication is temporarily disabled locally with `AUTH_ENABLED=false` in
`.env`. No bearer token is required. Create/select a client through `/api/v1/clients`,
then send its UUID in `X-Client-Id` for connections, tools, agents, and runs.
This mode allows any caller to select any enabled client; use it only for local
development. Set `AUTH_ENABLED=true` and restart to restore login enforcement.

## Run locally

Configure `.env` using `.env.example`, then start the existing Python environment:

```powershell
.venv/Scripts/python.exe -m uvicorn app.main:app --reload
```

Interactive API documentation is available at `/docs` and health at `/health`.
See [API setup and authentication](docs/api/README.md) for configuration details.

## Code layout

Each business module under `app/modules/` uses the same responsibilities:

- `router.py`: HTTP endpoints and dependencies.
- `schemas.py`: request validation and safe response contracts.
- `service.py`: business operations, authorization, and database queries.
- `models.py`: SQLAlchemy table mappings, when the module owns database tables.

Authentication uses Supabase Auth and therefore has no local database model.
`app/runtime/` orchestrates agent execution. Shared configuration, security,
database setup, and provider integrations have their own folders under `app/`.
SQL migrations in `supabase/migrations/` remain the schema source of truth.

See the [structure guide](docs/architecture/project-structure.md) for ownership
rules and the [repository instructions](AGENTS.md) before making changes.

## Checks

```powershell
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe -m ruff check app tests
.venv/Scripts/python.exe -m ruff format --check app tests
```

Unit tests live beside their implementation. HTTP contract tests live in
`tests/api/`, and tests spanning modules live in `tests/integration/`.
