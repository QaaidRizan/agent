# Agent Chat: follow up on an ERP request

**Status:** Design for review. No migration, deployment, or ERP action is part of this plan.

## What the user sees

Open **Run agent** on the saved agent's canvas. Start a chat or reopen one after a refresh. Keep the conversation, latest tool results and active question together. A new chat starts clean. Selecting an older reply shows the run that produced it, not the most recent run. Opening, refreshing, and switching sessions never send requests to the ERP.

Example using synthetic order PO-104:

> User: Change the offer price from 90 to 85.
>
> Agent: PO-104 has an offer price of 95, not 90. Change the offer price from 95 to 85?
>
> **Yes, change to 85** / **No, cancel**

Yes rechecks the order and applies only that change if still valid. No closes the proposal with no write. The user can instead correct the request. If they originally supplied PO-104, offer price 95 and target 85, the agent can proceed without a redundant question **only when the operation is already authorized**. A new value need not already exist in the ERP.

## Choice and boundaries

- Instructions alone can encourage questions but cannot persist a reply or enforce authorization. Browser storage cannot safely own approvals or resume on another device. Use a small server-side chat API over the existing run and audit infrastructure.
- Keep **Run Investigation** and existing single-run routes unchanged. No additional model, broad tool permission, provider change or new service. Start with mock/test data; enable writes only for the explicitly approved test agent, tool and connection. Recheck these on the server, not just in the UI.
- Apply the same rules to every schema-supported field. Never guess between order date and delivery date, price and offer price, or two product lines. Ask for a missing ID, field or target. If the record does not exist, request a corrected ID. Never substitute another order. A provider error is not evidence of a mismatch.

## Turn and confirmation rules

1. Authenticate and resolve tenant, owner, agent and enabled tools. Preserve preflight, run permissions, rate limits, timeout, prompt order and step limits. Load a bounded window of prior turns from this chat only. Treat history and ERP strings as untrusted data, not authorization.
2. Read the exact record, validate field names and types against the tool schema, and compare stated current values with the ERP. A clear authorized match may write once, then reread to verify. A missing or ambiguous detail asks a question without writing. A mismatch with a clear target creates one exact proposal showing verified field, current value and target.
3. Save the proposal server-side: random ID, owner, tenant, chat, agent, record and line IDs, typed field changes, snapshot/version, selected tool and destination fingerprint, expiry (proposed: 10 minutes). The client gets only a safe description and ID. Invalidate on correction, cancellation, replacement, archive or expiry.
4. Buttons, or a deliberate yes/no to the active question, submit a structured decision bound to that proposal ID. A bare or ambiguous reply never authorizes a write on its own. Atomically reserve the turn and consume the proposal once. Approval rechecks access, destination and fresh ERP values. If anything changed, ask again. Use a conditional update where supported; without one, document the read/write race and do not expand beyond the controlled test target.
5. Verify with a fresh lookup. Report success only for a matching result. If delivery is uncertain, mark it unverified, reconcile via reads/audit, and never automatically replay the write.

## Persistence and API

Use one additive Supabase SQL migration, then matching SQLAlchemy models. Store private chat sessions in `app.agent_chats` (client, agent, owner, title, timestamps, archive, pending state) and ordered turns in `app.agent_chat_turns` (request ID, fingerprint, state, redacted user/assistant messages, timestamps, optional run ID). Use composite foreign keys to the same tenant/agent and existing run, unique request ID per chat, one active turn per chat, an owner/updated index and no direct public table access. Do not rewrite prior runs.

Base: `/api/v1/agents/{agent_id}/chats`. Require builder access and owner scope for every operation. Derive identities from server context, never the body. Unrelated records return 404. Local auth-off mode has one shared development actor; require authentication before shared use.

| Method | Relative path | Contract |
| --- | --- | --- |
| GET | / | `{data:[{id,agent_id,title,updated_at}]}`, newest first, bounded |
| POST | / | `{title?}` creates an empty chat |
| GET | /{chat_id} | Return the saved chat; no execution |
| POST | /{chat_id}/messages | `{request_id,content}` **or** `{request_id,decision,proposal_id}`; decision is approve or decline |
| POST | /{chat_id}/archive | Hide from active list, invalidate pending approval, keep read-only history until expiry |

Create, read and message return the chat summary plus `messages:[{id,role,content,created_at,run_id?}]` and `pending_change:{id,description}|null`. Reject mixed, unknown or empty inputs. For a duplicate request return saved state, never a new run. Conflicting reuse, busy chats and stale decisions return 409. Commit the reservation before external calls. Reconcile interrupted turns rather than silently unlocking and resending.

Proposed limits: 4,000 characters per input, 100 turns per chat, last 12 turns within a token budget for model context. Redact secrets before storage and logging. Never store raw tool bodies, hidden prompts or credentials in chat. Keep the audit link rather than copying traces. Proposed retention: archive after 30 inactive days, purge chat data after 90 inactive days under approved policy; retain existing run/audit records under their own policy.

## Delivery and acceptance

1. Build the migration, API and persistence in isolation. Test clean install and upgrade on disposable PostgreSQL with seeded tenant A/B, two builders, a viewer, mock provider and fake ERP. Confirm no legacy route/schema regressions.
2. Exercise direct match, mismatch, follow-up correction, missing ID, ambiguous fields, declined and expired decisions, changed record/permissions, double-clicks, concurrent tabs, replay, timeout and provider failure. Assert zero writes on unconfirmed or forbidden cases and one verified write on valid approval.
3. Wire the separate Agents UI to list/create/resume chats, display safe action cards and link each turn to its own canvas trace. Test refresh, switching agents, keyboard submission and failed-network recovery with synthetic data.
4. Review the migration and target before applying. Release behind a disabled-by-default flag: database first, then API, then UI. Start read-only, then test the scoped sandbox write path. No real ERP calls during development. Verify retention and authenticated isolation before wider release.
5. Roll back by disabling chat, invalidating pending actions and reverting the UI/API. Keep additive tables for recovery; remove only by separate reviewed migration after retention checks. Reconcile outstanding writes first. Rolling back code does not undo an ERP change.
