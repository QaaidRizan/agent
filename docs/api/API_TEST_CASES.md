# FastAPI API Test Cases

Use this guide to manually exercise the backend through Swagger or `curl.exe`.
It follows the implemented routes and request models. Requests that change data
create database rows, so use a test client/account and remove test resources at
the end.

## Before you start

1. Start the API from the repository root:

   ```powershell
   .venv/Scripts/Activate.ps1
   uvicorn app.main:app --reload
   ```

2. Open `http://127.0.0.1:8000/docs`. Use the same API instance for all calls.
3. Sign in at `POST /api/v1/auth/signin`. Copy the `access_token` from the
   response, click **Authorize**, and paste the token. Swagger adds the
   `Bearer` prefix and sends it to protected routes. Do not paste the refresh
   token here.
4. These examples assume the account has `platform_admin: true` in Supabase
   `app_metadata`. If it does not, platform-admin operations below should return
   `403`; assign that claim using a trusted Supabase admin workflow.

Keep tokens and real ERP secrets private. Do not commit them, put them in bug
reports, or share screenshots that display them.

## 1. Health and authentication

### Health check

`GET /health`

Expected: `200` with `{"status":"ok"}`. This endpoint is public.

### Sign in

`POST /api/v1/auth/signin`

```json
{
  "email": "YOUR_SUPABASE_AUTH_EMAIL",
  "password": "YOUR_PASSWORD"
}
```

Expected: `200`, with a Supabase Auth response containing `access_token`,
`refresh_token`, and `user` (field availability can vary with project settings).
Copy `access_token` to Swagger's **Authorize** dialog.

### Check identity

`GET /api/v1/me`

Expected: `200`; check that `user_id` matches the signed-in account and
`platform_admin` is `true` for the initial admin account. The `client` may be
`null` until the user has a client membership.

### Signup (optional; creates a real Auth user)

Use a new test email, not an account that already exists:

`POST /api/v1/auth/signup`

```json
{
  "email": "YOUR_NEW_TEST_EMAIL",
  "password": "A-Strong-Test-Password-123"
}
```

Expected: `201`. If Supabase email confirmation is enabled, the response may
have `session: null`; confirm the email before trying to sign in. A newly
registered user does not automatically get platform-admin privileges or client
membership.

### Refresh token (optional)

`POST /api/v1/auth/refresh`

```json
{
  "refresh_token": "YOUR_CURRENT_REFRESH_TOKEN"
}
```

Expected: `200` with a new session. Use the **new** access token and refresh
token for subsequent calls because Supabase may rotate refresh tokens.

## 2. Authentication failure checks

Run these separately from the happy path:

| Request | Expected result |
| --- | --- |
| `GET /api/v1/me` with no token | `401 unauthorized`, `Bearer token required` |
| Protected request with a made-up/expired token | `401 unauthorized` |
| `POST /api/v1/auth/signin` with a wrong password | `401 unauthorized` |
| `POST /api/v1/auth/signup` with a malformed email or password under 8 characters | `400 validation_error` |
| `POST /api/v1/auth/signout` without a token | `401 unauthorized` |

## 3. Create the first test client and membership

`POST /api/v1/clients` (platform admin only)

```json
{
  "name": "ERP API Test Client"
}
```

Expected: `201`. Save the returned `id` as `CLIENT_ID`.

Get the current account ID from `GET /api/v1/me` (`user_id`), then add the
current user to the client:

`POST /api/v1/clients/CLIENT_ID/members`

```json
{
  "user_id": "YOUR_USER_ID_FROM_ME",
  "role": "admin"
}
```

Expected: `201`. A user can be added only if that UUID belongs to a Supabase
Auth user. Then set `X-Client-Id` to the returned `client_id` in Swagger's
**Parameters** field for tenant-scoped requests. Alternatively, send
`X-Client-Id: CLIENT_ID` in `curl.exe` requests. `GET /api/v1/clients` should
include the new client for a platform admin.

If this test client already exists, create a uniquely named one or use its
existing ID; duplicate client names return `409 conflict`.

## 4. Connection endpoints

Use a real HTTPS ERP API base URL that you control and that the backend can
reach. The API blocks private/loopback destinations. The example values below
are placeholders; replace them with your ERP's real health/read endpoint and
credential. Do not use a production write endpoint: tools only support GET.

`POST /api/v1/connections`

```json
{
  "name": "Test ERP",
  "base_url": "https://YOUR-ERP-HOST",
  "auth_type": "api_key_header",
  "auth_header_name": "X-API-Key",
  "secret": "YOUR_TEST_ERP_API_KEY"
}
```

Expected: `201` with the connection fields and `has_secret: true`. The secret
must not appear in the response. Save `id` as `CONNECTION_ID`.

| Test | Request | Expected |
| --- | --- | --- |
| List | `GET /api/v1/connections` | `200`; newly created connection is listed |
| Read | `GET /api/v1/connections/CONNECTION_ID` | `200`; no secret value is returned |
| Update | `PATCH /api/v1/connections/CONNECTION_ID` with `{"name":"Test ERP Updated"}` | `200`; updated name |
| Reachability | `POST /api/v1/connections/CONNECTION_ID/test` with `{"path":"/YOUR/READ-ONLY/HEALTH-PATH"}` | `200`; inspect `ok` and `status_code` |

The connection-test endpoint returns HTTP `200` even when the ERP check itself
fails; inspect its `ok` and `error` fields. A connection cannot be deleted
while a tool still uses it (`409`).

## 5. Tool endpoints

Create a read-only GET tool for a real endpoint on the test ERP. Match the
placeholder name and response field paths to the JSON your ERP actually returns.

`POST /api/v1/tools`

```json
{
  "name": "get_test_invoice",
  "description": "Fetch one test invoice by its invoice identifier.",
  "connection_id": "CONNECTION_ID",
  "method": "GET",
  "url_template": "/YOUR/INVOICE/PATH/{invoiceId}",
  "input_schema": {
    "type": "object",
    "properties": {
      "invoiceId": { "type": "string" }
    },
    "required": ["invoiceId"],
    "additionalProperties": false
  },
  "response_fields": ["id", "status", "total"]
}
```

Expected: `201`, with `scope: "client"`, `type: "read"`, and `enabled: true`.
Save `id` as `TOOL_ID`.

| Test | Request | Expected |
| --- | --- | --- |
| List | `GET /api/v1/tools` | `200`; internal and client tools visible to this client |
| Read | `GET /api/v1/tools/TOOL_ID` | `200`; created tool |
| Execute sample | `POST /api/v1/tools/TOOL_ID/test` with `{"input":{"invoiceId":"YOUR_TEST_INVOICE_ID"}}` | `200`; inspect `ok` and trimmed `result` |
| Update | `PUT /api/v1/tools/TOOL_ID` with the editable tool configuration, including `method` | `200`; updated tool |

The tool-test API can return `200` with `ok: false` when the ERP call fails.
Invalid tool schemas, unsupported methods (such as DELETE), or placeholders that do not match a
required input property should be rejected (usually `422`).

## 6. Agent and run endpoints

Creating and running an agent calls Anthropic. Configure a valid
`ANTHROPIC_API_KEY`, and use a Claude model ID available to that account.

`POST /api/v1/agents`

```json
{
  "name": "Test Invoice Agent",
  "description": "Test the read-only invoice lookup flow.",
  "model": "YOUR_ANTHROPIC_MODEL_ID",
  "external_prompt": "Look up the requested test invoice and summarize its status and total.",
  "max_steps": 4,
  "timeout_seconds": 60,
  "tool_ids": ["TOOL_ID"]
}
```

Expected: `201`. Save `id` as `AGENT_ID`. Non-platform-admin users should omit
`internal_prompt`; updating that field requires platform-admin access.

| Test | Request | Expected |
| --- | --- | --- |
| List | `GET /api/v1/agents` | `200`; includes the test agent |
| Read | `GET /api/v1/agents/AGENT_ID` | `200`; agent and selected tools |
| Update | `PATCH /api/v1/agents/AGENT_ID` with `{"description":"Updated API test agent."}` | `200` |
| Start run | `POST /api/v1/agents/AGENT_ID/runs` with `{"input":"Look up test invoice YOUR_TEST_INVOICE_ID."}` | `201`; inspect `status`, `output`, and `error` |
| Agent run history | `GET /api/v1/agents/AGENT_ID/runs` | `200`; includes the run |
| Run list | `GET /api/v1/runs` | `200`; includes the run |
| Run details | `GET /api/v1/runs/RUN_ID` | `200`; includes recorded steps |

Agent execution can finish with a run status such as `failed`, `max_steps`, or
`timeout` while the HTTP request itself is `201`. Review the returned `status`
and `error` fields. If no Anthropic key is configured, run creation will not
complete successfully.

## 7. Permission, validation, and tenant-isolation checks

These checks help confirm that authorization works as well as the happy path:

1. Call `POST /api/v1/clients` with a non-admin user token: expect `403`.
2. Remove the bearer token and call `GET /api/v1/agents`: expect `401`.
3. Create a connection with `base_url: "http://localhost:8000"`: expect `400`.
4. Create a tool with `method: "POST"`: expect `400` validation error.
5. From a second client membership, request the first client's
   `GET /api/v1/connections/CONNECTION_ID`: expect `404`.
6. Try to update an internal tool: expect `403`.
7. Try to delete an agent that already has a run: expect `409`; disable it
   instead.

Exact validation codes may vary by the failure point, but responses use the
project's standard `{ "error": { "code", "message", "details" } }` envelope.

## 8. Sign out and cleanup

Call `POST /api/v1/auth/signout` with the active access token. Expected: `200`
with `{"message":"Signed out"}`. Sign in again if you need to continue cleanup.

Delete resources in dependency order: agent (only if it has no runs), tool,
then connection. An agent with run history cannot be deleted (`409`); disable
it instead. Runs are history records and have no delete endpoint. Keep the test
client if it contains run history, or remove test memberships through a trusted
database/admin workflow when appropriate.

## Request examples with curl.exe

PowerShell example for a protected request after signing in:

```powershell
$baseUrl = "http://127.0.0.1:8000"
$accessToken = "PASTE_ACCESS_TOKEN_HERE"
$clientId = "PASTE_CLIENT_ID_HERE"

curl.exe -i "$baseUrl/api/v1/me" `
  -H "Authorization: Bearer $accessToken"

curl.exe -i "$baseUrl/api/v1/clients" `
  -H "Authorization: Bearer $accessToken" `
  -H "X-Client-Id: $clientId"
```

In Swagger, **Authorize** stores the bearer token for requests made from that
Swagger page; it does not add `X-Client-Id`. Select/pass the client ID separately
on tenant-scoped routes when needed.
