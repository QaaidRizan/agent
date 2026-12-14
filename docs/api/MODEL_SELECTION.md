# Provider and model selection

The backend uses shared server API keys and stores one current model choice per
agent. In this application an organization is `client_id`, resolved from the
request context. The UI does not send API keys or `client_id` in selection bodies.

## Server setup

Apply the `agent_model_selection` SQL migration in `supabase/migrations` before
starting this backend version. Configure `.env`, then restart the API:

```dotenv
GEMINI_API_KEY=your-google-ai-studio-key
OPENAI_API_KEY=
ANTHROPIC_API_KEY=
DEEPSEEK_API_KEY=
GROQ_API_KEY=
```

Only configure the providers you use. Keys remain in server configuration, are
excluded from configuration reprs, and are never included in catalog responses,
agent records, run records, prompts, or provider error messages. There is no
credential table or public API for changing these server keys. All organizations
share each provider's account, quota, and billing.

## Dropdown APIs

Send the same authentication and `X-Client-Id` headers used by agent endpoints.
Both metadata endpoints require a selected tenant and at least viewer access.

| Request | Purpose |
| --- | --- |
| `GET /api/v1/model-providers` | Provider names and server key configuration status |
| `GET /api/v1/model-catalog` | All supported provider/model choices |
| `GET /api/v1/model-catalog?provider=gemini&free_only=true` | Free-tier Gemini models |
| `GET /api/v1/model-catalog?provider=groq&free_only=true` | Groq models available on its Free Plan |
| `GET /api/v1/model-catalog?provider=openai` | Models under a selected provider |

Provider values are `gemini`, `openai`, `anthropic`, `deepseek`, and `groq`. Both `Provider`
and `ModelId` are enums in OpenAPI. The catalog is maintained in
`app/core/model_catalog.py`; do not duplicate this list in the UI.

Provider results use `{"data":[{"provider":"gemini","label":"Google Gemini (AI Studio)",
"configured":true,"credential_scope":"server"}]}` (one entry per provider).
`configured` checks that a key exists, not that the provider has accepted it.

Example catalog entry:

```json
{
  "id": "gemini-3.5-flash-lite",
  "provider": "gemini",
  "label": "Gemini 3.5 Flash-Lite",
  "free_tier": true,
  "preview": false,
  "access_note": null,
  "credentials_configured": true,
  "recommended": true,
  "supports_tools": true,
  "source": "https://ai.google.dev/gemini-api/docs/pricing"
}
```

The response wraps entries in `data`, with `verified_at`, `scope`, and
`free_tier_note`. Display `label`, submit `id`, and display `access_note` when set.
Allow saving a choice before configuring a key; disable Run or show a setup
message when `credentials_configured` is false.

The reviewed catalog as of 2026-10-22 includes these free-tier, text/function
calling Gemini models:

- `gemini-3.8-flash`
- `gemini-3.6-flash`
- `gemini-3.5-flash-lite` (default)
- `gemini-3.1-flash-lite`
- `gemini-3-flash-preview`
- `gemini-2.5-pro`
- `gemini-2.5-flash`
- `gemini-2.5-flash-lite`

The catalog covers models usable by this text and tool execution runtime. It
excludes image generation, speech, live audio, and embeddings. Gemini 2.5 access
is restricted to eligible existing projects. This is a reviewed allowlist, not a
live account model-discovery API; update the enum and entries when models retire.

Free API tier eligibility differs from free use of the AI Studio website. Quotas,
region, project access, and billing status still apply. `free_only` filters the
catalog; it does not impose a spending cap or force a paid project onto the free
tier. See [Google API pricing](https://ai.google.dev/gemini-api/docs/pricing) and
[model availability](https://ai.google.dev/gemini-api/docs/models).

Other providers have supported choices available in the same catalog, without a
free-tier claim: [OpenAI models](https://developers.openai.com/api/docs/models),
[Anthropic models](https://platform.claude.com/docs/en/models/overview), and
[DeepSeek models](https://api-docs.deepseek.com/quick_start/pricing/).

Groq's Free Plan currently lists `openai/gpt-oss-20b` and
`openai/gpt-oss-120b` as tool-capable chat models. They appear as free-tier
choices with account rate limits; using a paid Groq plan may incur token charges.
See [Groq supported models](https://console.groq.com/docs/models),
[tool use](https://console.groq.com/docs/tool-use/overview), and
[rate limits](https://console.groq.com/docs/rate-limits).

## Save a selection

Create an agent using `POST /api/v1/agents`:

```json
{
  "name": "Invoice assistant",
  "provider": "gemini",
  "model": "gemini-3.5-flash-lite",
  "external_prompt": "Check invoices using the available tools.",
  "tool_ids": []
}
```

Omitting `model` selects the default. Omitting `provider` infers it from `model`.
`PATCH /api/v1/agents/{agent_id}` also accepts `provider` and `model`; when switching
providers, send both. Unknown enum values return 400 `validation_error`; a known
model paired with the wrong provider returns 422 `model_selection_invalid`.

For a dedicated settings screen, use:

```http
PUT /api/v1/agents/{agent_id}/model-selection
Content-Type: application/json

{"provider":"gemini","model":"gemini-3.5-flash-lite"}
```

This endpoint requires builder/admin access. `GET` on the same URL requires
viewer access. The result includes `id`, `client_id`, `agent_id`, `provider`,
`model`, `created_by`, `updated_by`, `created_at`, and `updated_at`. Another
tenant's agent returns 404. Updating the choice preserves its selection ID.
Agent responses also include `provider` and `model_selection_id`.

## Check a saved agent before a run

`GET /api/v1/agents/{agent_id}/run-preflight` requires the same builder permission
and tenant selection as starting a run. Save edits before checking. It returns
HTTP 200 with `{"ready": true, "issues": []}` or, for example:

```json
{
  "ready": false,
  "issues": [
    {"code": "model_not_selected", "message": "Select a provider and model for this agent."}
  ]
}
```

The check covers agent enablement, the saved provider/model pair, server key
presence, unique enabled tool names, tool schema/request mappings, and active
tenant connections. Disabled tools are ignored, just as in the run loop.
A missing or foreign agent returns 404; viewers get 403.

It does not create a run, contact a provider or ERP, or check credentials
against a remote service. Normal HTTP request auditing still applies. Readiness
does not guarantee model acceptance, valid tool calls, quotas, or service
availability. For failures during a run, inspect its audit events.

## Runs

```http
POST /api/v1/agents/{agent_id}/runs
Content-Type: application/json

{"input":"Check invoice INV-001","context":{}}
```

The server reads the saved choice once, resolves the shared provider key, and
dispatches to Gemini GenerateContent, OpenAI Responses, Anthropic Messages,
DeepSeek Chat Completions, or Groq Chat Completions. It preserves each provider's tool-call history and
keeps existing tool permissions, input validation, step limits, and timeout.

Each run records `provider`, `model`, and `model_selection_id`. Its provider/model
snapshot remains unchanged when the agent's current selection changes. The
selection ID links to the current selection record; use the run's own snapshot
for historical model details.

For step-by-step debugging, builders can call `GET /api/v1/runs/{run_id}/audit`.
It returns ordered `llm_request`, `llm_response`, `tool_call`, `tool_result`, and
`run_finished` events. Request events include method, provider URL, exact JSON
body sent to the model (instructions, conversation, and tool declarations),
provider/model, and loop number. Response events include the model's returned
text/tool calls, finish reason, token usage, and HTTP status. Provider-private
reasoning fields are omitted. Tool events include the selected tool definition,
arguments, result, duration, and safe error. The completion event records the
final status and output.

Trace entries exclude HTTP headers and API keys, mask credential-like JSON
fields, and cap each payload at 512 KB (truncated values are marked). Platform
administrators can view the full assembled instructions; other tenant users see
system instruction fields masked because they contain private platform and
developer instructions. User input, model answers, and ERP results may contain
business-sensitive information; restrict builder access accordingly. Run traces
are stored separately in `app.agent_run_audits`, outside the general API audit
history.

A missing key returns 409 `provider_not_configured` before starting a run. A
missing selection returns 409 `model_not_selected`. Provider failures after a run
starts return the normal run response (HTTP 201) with `status: "failed"` and a
safe `error`, such as `provider_rate_limited` or `model_unavailable`. The server
does not silently fall back to a different provider or paid model.

For newly recorded non-2xx model responses, inspect the matching `llm_response`
event in `GET /api/v1/runs/{run_id}/audit`. Its HTTP status and loop number are
on the event. The existing `response_payload.error` remains unchanged; two
additional fields describe the provider rejection. For example:

```json
{
  "error": "provider_request_failed",
  "diagnostic_code": "tool_call_invalid",
  "diagnostic_hint": "The model generated an invalid tool call. Check tool names and argument schemas."
}
```

The category and hint come from fixed server-side values, never raw upstream
messages, failed generations or attempted arguments. Categories distinguish
tool definitions, generated calls, argument and tool-result errors, unsupported
options, request parameters, context limits, account access, quota, rate limits
and availability. `request_rejected` means no specific reason could be established.
Older responses may have only `error`; do not infer the cause from HTTP 400 alone.
No request is replayed and no migration is required.

## Persistence and compatibility

`app.model_selections` has a unique `agent_id`, tenant/agent composite foreign key,
provider constraint, actor fields, timestamps, RLS, and audit trigger. Agent model
changes and selection changes commit together. `agents.model` is kept as a
compatibility mirror; runtime routing uses the selection record.

The migration backfills recognizable legacy model prefixes without changing the
existing model. Unrecognized legacy agents need a new selection. Recognized but
retired models remain visible until changed to an allowed catalog entry.
Historical runs retain their existing model and get a provider inferred where
possible; their selection reference may be null.

Run the normal test suite with `.venv/Scripts/python.exe -m pytest -q`. Set
`RUN_MODEL_DB_TESTS=1` to include the opt-in database tests against a migrated
database. These use synthetic records inside a rolled-back outer transaction.
Provider HTTP tests use mocked responses; a real API key and project access are
needed to verify live inference.
