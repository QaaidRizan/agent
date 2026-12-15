# FastAPI API

API calls and committed data changes are stored in the database [audit trail](AUDIT_TRAIL.md).
Apply its migration before running this backend version. Admins can read history through
`GET /api/v1/audit-events`; responses include `X-Request-Id` for correlation.

Frontend handoff: [Admin dashboard UI and API wiring](ADMIN_DASHBOARD_UI_SPEC.md) covers client onboarding, connections, tools, agents, runs, permissions, and known API gaps.

The backend implements the MVP contract in [the API specification](../api_spec/ERP_AGENT_PLATFORM_API_SPEC.md). Start it with `uvicorn app.main:app --reload`; interactive documentation is at `/docs`, and the OpenAPI document is at `/openapi.json`. The API prefix is `/api/v1`; `/health` is public.

Set `DATABASE_URL` and `SECRET_ENCRYPTION_KEY_V1` in `.env`. When `AUTH_ENABLED=true`, also configure `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, and `SUPABASE_JWKS_URL` (or `SUPABASE_JWT_SECRET` for legacy HS256 tokens). The encryption key must be a base64-encoded 32-byte value and must be backed up securely: losing it makes stored ERP credentials unreadable. CORS allows all origins, methods, and request headers; `FRONTEND_ORIGIN` no longer restricts access. Cross-origin cookie credentials are not enabled. Set `GEMINI_API_KEY` for Google AI Studio, or the corresponding shared server key for another provider. See [model selection and UI dropdown APIs](MODEL_SELECTION.md) for provider/model enums, migration setup, and agent/run examples.

For local ERP testing only, set `ALLOW_INSECURE_LOCAL_CONNECTIONS=true`. This permits HTTP only for `localhost`, `127.0.0.1`, and `::1`; keep it `false` outside development.

With `AUTH_ENABLED=false`, send only `X-Client-Id` on tenant requests. With authentication enabled, send `Authorization: Bearer <Supabase access token>` on protected requests. Users with several memberships send `X-Client-Id`. A platform admin selecting a client also sends `X-Client-Id`. The account's `app_metadata.platform_admin` flag must be set through Supabase's trusted admin workflow; user-editable metadata does not grant this role.


## Authentication setup

### Current local mode: no login

`AUTH_ENABLED=false` disables bearer-token checks and omits `/api/v1/auth/*`
from the API. List or create clients without a token, then send `X-Client-Id`
with an enabled client's UUID for tenant operations. An absent tenant header
returns 400 on tenant endpoints; an unknown or disabled client returns 404.
Requests remain filtered by the selected client, but any caller can select any
enabled client in this development mode.

`GET /api/v1/me` returns the selected client and the stable `DEVELOPMENT_USER_ID`
used for run history. No Supabase login or membership is needed. Connection and
agent CRUD remain available; internal prompts and global internal tools remain
protected from edits. Membership creation still references existing Supabase
users in the database and is unnecessary for this mode.

Set `AUTH_ENABLED=true` and restart the API to restore the authentication flow
below. Supabase Auth settings and bearer tokens are only required in that mode.

### Authenticated mode

FastAPI provides a small proxy to Supabase Auth. `POST /api/v1/auth/signup` accepts `{ "email", "password" }`; `POST /api/v1/auth/signin` accepts the same shape and returns Supabase's user/session payload. Signup can return `session: null` when email confirmation is enabled. `POST /api/v1/auth/refresh` accepts `{ "refresh_token" }` and returns a rotated session. `POST /api/v1/auth/signout` accepts the user's `Authorization: Bearer <access_token>` header. Supabase Auth remains responsible for password storage and token issuance; FastAPI never stores passwords or refresh tokens. Use only the project's publishable key in this API, never its service-role key.

Send the returned access token as `Authorization: Bearer <access_token>` on protected requests. `GET /api/v1/me` verifies the token and returns the active client, membership roles, and `platform_admin` status. Auth routes are public, so the frontend should also apply sensible sign-up/sign-in rate limits and avoid logging credentials or tokens.

For the first platform admin, set `app_metadata.platform_admin` to `true` using a trusted Supabase admin operation. The flag is already set for the initial n8n administrator. Sign out and sign in again (or refresh the session) to get an access token containing the updated claim. With that token, call `POST /api/v1/clients` to create a client, then `POST /api/v1/clients/{client_id}/members` to add the user. Use the returned client ID in `X-Client-Id` when calling tenant-scoped routes.

Connections call HTTPS ERP endpoints. Client tools can use `GET`, `POST`, `PUT`, `PATCH`, or `DELETE`; non-GET tools can change ERP data. The method is optional: on create it defaults to `GET`, and on update an omitted/null method leaves the saved value unchanged. Only add write tools for the exact operations the tenant intends to permit, and use an agent run to make a write only when the user clearly requests that change. Testing a write tool performs the real ERP request and requires `confirm_write: true`. Agent runs are synchronous and can last up to 300 seconds, so set the deployment's request timeout accordingly. A run that ends in `failed`, `max_steps`, or `timeout` still has HTTP status 201; inspect its `status` and `error` fields. Run history and steps are in `/api/v1/runs`.

Run checks with `.venv/Scripts/python.exe -m pytest -q` and `.venv/Scripts/python.exe -m ruff check app tests` on Windows.

## Optional Langfuse run tracing

Set `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, and `LANGFUSE_BASE_URL` in `.env`
to export one trace per completed agent run. For Langfuse JP Cloud, use
`LANGFUSE_BASE_URL=https://jp.cloud.langfuse.com`. Set `LANGFUSE_ENVIRONMENT` to
`development`, `staging`, or `production` so test traces do not mix with production.
Tracing stays off unless all three connection settings are present. The backend
uses its existing `httpx` dependency to send OTLP/HTTP to Langfuse; it adds no
Python package and does not change agent execution when export fails.

Each trace contains an agent root, a generation for every model call, and a tool
observation for every recorded tool call. It includes model, token counts,
timings, run status, tenant/agent/run IDs, and structural input/output summaries.
It excludes prompt text, case text, tool arguments, ERP results, credentials,
and provider request/response bodies. Use the tenant-owned run and agent-audit
endpoints when the full redacted execution detail is needed locally.

Business endpoints use explicit response models in each module's `schemas.py`.
List endpoints share the `{data, next_cursor, total}` envelope and default to 10 records per request (clients may request 1–100 with `limit`). `total` counts the selected tenant and filters before the cursor. Private agent prompts and
run prompt snapshots are omitted for non-platform-admin callers. Supabase Auth
sign-up, sign-in, and refresh responses retain the provider's JSON payload.

Use `app.main:app` as the application entry point; the old `invoice_api:app`
compatibility entry point has been removed.
