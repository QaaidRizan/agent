# Agent Chat API

An opt-in companion to Run Investigation. The existing `/agents/{agent_id}/runs` routes and saved agent/tool records do not change.

## Release gates

1. Review and apply `supabase/migrations/20261214074729_add_private_agent_chats.sql` to the intended database, after the existing run audit migrations. Test the upgrade on disposable PostgreSQL first. Do not run a bulk migration against an untracked database.
2. Set `AGENT_CHAT_ENABLED=true` **only after** the new tables are available. Default false: no chat routes in OpenAPI, no startup query against either new table. The existing application keeps working without them.
3. Chat is read-only by default. `AGENT_CHAT_SANDBOX_WRITES` is a separate, default-off switch. It is not a general write permission. The executor independently checks the local development actor, approved tenant/agent, exact sandbox endpoint, configured tool IDs, schema, and current ERP contents. Never use unauthenticated dev mode in a shared environment. Confirm the destination and test dataset before any sandbox exercise.
4. To disable: stop new submissions, reconcile uncertain or active operations, invalidate outstanding proposals, then turn chat off. Keep the additive tables until data-retention review. Neither disabling the feature nor reverting code reverses an ERP mutation.

## HTTP contract

Base path: `/api/v1/agents/{agent_id}/chats`. Builder or higher plus the same server-resolved client, agent and owner are required. The regular tenant header applies. In local auth-off development, everyone uses the same development actor. No client-specified owner, history or execution payload is accepted.

| HTTP | Relative path | Body and result |
| --- | --- | --- |
| GET | (base) | `{data:[{id,agent_id,title,updated_at}]}`, latest first, active only |
| POST | (base) | `{}` or `{title}`; 201 and empty chat. Title up to 120 characters. |
| GET | `/{chat_id}` | Full chat; safe to refresh, does not execute |
| POST | `/{chat_id}/messages` | One text turn or one explicit proposal decision (below); returns saved chat |
| POST | `/{chat_id}/archive` | No body. Returns read-only archived chat and clears pending approval |

All IDs are UUIDs. Chat = summary + `state`, `messages`, and `pending_change`. Message: `{id,role,content,created_at,run_id}`, where role is user or assistant and run ID may be null. Use the run ID on that specific reply for the existing run detail and audit routes. A pending change is null or `{id,description,expires_at}`; its validated private payload never comes from the client.

Text turn:

```json
{"request_id":"93727aef-f3b5-4757-b9f8-b0fa2bd7f65d","last_message_id":null,"content":"Which order fields can I check?"}
```

Decision (use the IDs received for this chat, not the example values):

```json
{"request_id":"03da58dd-6e47-48ae-a7b9-07c72370f32c","last_message_id":"ccd2c394-a274-4b13-98ce-40d79017adfc","decision":"decline","proposal_id":"5344c7ea-ed45-4524-9b39-15470861a7ac"}
```

- Send a new request ID for each deliberate action. Include the last displayed message ID (null if empty) to reject stale tabs. Reuse the identical body, including request ID, only to recover from a lost response. Use GET for normal refreshes. A duplicate returns current saved state without another execution. Do not generate a new request ID to retry an unverified operation.
- Use `approve` or `decline` only on a visible, exact proposal. Plain text alone is not a proposal decision. Declining, replacing the request, or archiving invalidates approval. A pending proposal expires in 10 minutes. Approval claims the proposal before execution and requires a fresh lookup.
- `ready` accepts a message. `running` requires refresh, `uncertain` requires manual reconciliation of audit and ERP, `archived` and `full` are read-only. No automatic replay. A successful HTTP response means the conversation was saved, not that an ERP change occurred. Read the returned reply and its run status.
- 400 malformed input, 403 insufficient role, 404 disabled route or unavailable chat, 409 state conflict, stale decision or request ID reuse. Never merge histories from different chats.
- Limits: 4,000 characters per message; 100 turns per chat; 50 active sessions per owner and agent. Only the last 12 turns within the runtime budget are quoted as context. Keep credentials out of chat. History is not shared through run input/output or run steps. Archive is not deletion. Automatic retention/purge is not enabled; approve a retention policy before shared rollout.

## Sandbox commands

For the designated local test agent, AGENT_CHAT_SANDBOX_DATE_PATCH=true
selects the pinned date-only PATCH tool instead of the legacy PUT mode. Attach
the enabled date tool and lookup tool to the agent. Both ordinary requests and
slash commands require approval in date-only mode. An incorrect old date
blocks the proposal and asks for the actual date. Both modes default off.

Plain-language changes require review, even when the extracted values look plausible. For one explicitly authorized direct change to an unlinked draft order, the exact form is `/change <order-uuid> <field> from <current> to <new>`. A current-value mismatch creates an approval instead of applying the change. Unsupported or ambiguous edits cannot produce a direct update. The test ERP does not support conditional PUT: a read, a configuration check and a verification read reduce but cannot eliminate races with another writer. Do not use this path for production.

## Verification

Run `python -m pytest -q tests/api/test_agent_chat.py tests/integration/test_agent_chat_execution.py` with an isolated test configuration. PostgreSQL cases require `RUN_AGENT_CHAT_DB_TESTS=1` and an already migrated, disposable loopback database whose name starts with `chat_test_`. They commit synthetic records to test cross-request behavior; discard the database afterward. The model and ERP transports are mocked.
