# 01 - Next.js UI project structure

Extension: add an admin-only `/clients/[clientId]/audit` screen and `features/audit/`
when implementing the [database audit trail](AUDIT_TRAIL.md).

Frontend implementation guide for the ERP Agent Platform. Prepared 2026-10-21.

Read in order:

1. **This file:** application skeleton, routes, ownership, and build order.
2. [Design style](UI_02_DESIGN_STYLE.md): visual tokens, components, and screen layouts.
3. [API wiring](UI_03_API_WIRING.md): current FastAPI contracts and integration behavior.

## Scope and assumptions

Use your already-created **Next.js + TypeScript + Tailwind CSS** project. The frontend project was not supplied for inspection, so this is a proposed structure to adapt to its installed versions and conventions. Keep existing configuration, package manager, and lockfile. Do not run a new project generator or replace working setup files.

These files document the separate frontend. All application paths below belong in that frontend repository. This backend repository continues to contain Python/FastAPI code and documentation only. Repository rules remain at [AGENTS.md](../../AGENTS.md).

Assume the Next.js App Router. If your project already uses root-level `app/`, omit `src/` from the map; do not create a second application root. If it uses the Pages Router, agree on migration before applying this route map.

Use installed UI components and utilities where available. Native `fetch`, React state/context, semantic HTML, and Tailwind are enough for the first implementation. Additional packages such as component libraries, query clients, form libraries, schema generators, or icon packs require approval before installation.

## Product journey

```text
Select/create client
  -> Save and test ERP connection
  -> Create and test tenant-configured read and write tools
  -> Configure agent and selected tools
  -> Submit an invoice investigation
  -> Read the result and inspect recorded steps
```

The current local backend has login disabled. Start with a client selector and workspace, not a sign-in requirement. Authenticated deployments can enable the sign-in and membership flows described in guide 03.

The UI manages platform records and tenant-configured ERP tool methods. Invoice arithmetic, comparisons, prompt assembly, and agent execution stay in FastAPI.

## Proposed frontend folder map

Create each file when its screen or responsibility is implemented; this is not an empty-file scaffolding checklist.

```text
frontend/
|-- package.json                         # Existing dependencies and scripts
|-- <existing-lockfile>                   # Preserve the current package manager
|-- next.config.*                        # Existing Next.js configuration
|-- tsconfig.json
|-- postcss.config.*                     # Preserve installed Tailwind setup
|-- .env.example                         # Public API origin and UI mode only
|-- public/                              # Static brand assets, if needed
|-- src/
|   |-- app/
|   |   |-- layout.tsx                   # HTML/body, global CSS, metadata
|   |   |-- globals.css                  # Tailwind entry and visual tokens
|   |   |-- page.tsx                     # Route to client selection/workspace
|   |   |-- not-found.tsx
|   |   |-- (auth)/
|   |   |   `-- sign-in/page.tsx         # Used only when auth is enabled
|   |   `-- (dashboard)/
|   |       |-- layout.tsx               # Shared session/shell boundary
|   |       |-- error.tsx                # Unexpected render-error fallback
|   |       `-- clients/
|   |           |-- page.tsx             # Directory / membership chooser
|   |           |-- new/page.tsx
|   |           `-- [clientId]/
|   |               |-- layout.tsx      # Tenant boundary + workspace shell
|   |               |-- loading.tsx
|   |               |-- page.tsx         # Setup overview
|   |               |-- connections/
|   |               |   |-- page.tsx
|   |               |   |-- new/page.tsx
|   |               |   `-- [connectionId]/page.tsx
|   |               |-- tools/
|   |               |   |-- page.tsx
|   |               |   |-- new/page.tsx
|   |               |   `-- [toolId]/page.tsx
|   |               |-- agents/
|   |               |   |-- page.tsx
|   |               |   |-- new/page.tsx
|   |               |   `-- [agentId]/
|   |               |       |-- page.tsx
|   |               |       `-- run/page.tsx
|   |               `-- runs/
|   |                   |-- page.tsx
|   |                   `-- [runId]/page.tsx
|   |-- components/
|   |   |-- ui/                         # Button, field, badge, dialog, panel
|   |   `-- shell/                      # Sidebar, top bar, page header
|   |-- features/
|   |   |-- session/                    # Identity, tenant selection, UI permissions
|   |   |-- clients/                    # Directory, creation, overview, add member
|   |   |-- connections/                # List, form, saved-connection test panel
|   |   |-- tools/                      # Catalog, JSON form, test panel
|   |   |-- agents/                     # Editor, tool picker, prompt permissions
|   |   `-- runs/                       # Case form, history, result, step timeline
|   `-- lib/
|       |-- api/
|       |   |-- client.ts               # Fetch, headers, errors, 204 handling
|       |   `-- contracts.ts            # Types matching live OpenAPI
|       `-- format.ts                  # Date/duration/number display only
`-- tests/                              # Use existing frontend test convention
```

Inside a feature, start with `api.ts` for endpoint calls and named components such as `connection-form.tsx` and `connection-list.tsx`. Add a hook such as `use-connections.ts` only when it owns reusable loading/mutation state. Keep one-off helpers beside their owner. API DTOs live in `lib/api/contracts.ts`; a feature can own separate form-state types.

Next.js route groups such as `(dashboard)` organize routes without adding a URL segment. Dynamic folders such as `[clientId]` represent URL parameters. `page.tsx` exposes the screen and `layout.tsx` supplies shared layout. Follow the installed version's parameter types. See [Next.js project structure](https://nextjs.org/docs/app/getting-started/project-structure).

## Route and screen responsibilities

All routes here are frontend URLs. API URLs use `/api/v1` as documented in guide 03.

| UI URL | Screen responsibility | Main action |
| --- | --- | --- |
| `/` | Resolve session mode and current workspace | Continue to client selection |
| `/sign-in` | Authenticated-mode email/password form | Sign in |
| `/clients` | Local/admin client directory; regular user membership chooser | Select client / Add client if allowed |
| `/clients/new` | Create a client organization | Create client |
| `/clients/[clientId]` | Setup checklist and honest loaded-record summaries | Continue setup |
| `/clients/[clientId]/connections` | Saved ERP connections | Add connection |
| `/clients/[clientId]/connections/new` | Connection creation | Save connection |
| `/clients/[clientId]/connections/[connectionId]` | Edit/test connection | Save changes |
| `/clients/[clientId]/tools` | Client/internal tool tabs | Add client tool |
| `/clients/[clientId]/tools/new` | HTTP tool definition | Save tool |
| `/clients/[clientId]/tools/[toolId]` | Definition and saved-tool test | Save / Test |
| `/clients/[clientId]/agents` | Agent directory | Create agent |
| `/clients/[clientId]/agents/new` | Agent settings and tool selection | Create agent |
| `/clients/[clientId]/agents/[agentId]` | Agent configuration and history link | Save changes |
| `/clients/[clientId]/agents/[agentId]/run` | Independent investigation submission | Run investigation |
| `/clients/[clientId]/runs` | Filtered execution history | Open run |
| `/clients/[clientId]/runs/[runId]` | Saved result, diagnostics, and steps | Prepare another run |

## Rendering and component boundaries

Keep root layouts and simple route wrappers as Server Components. Put interactive forms, client selection, browser requests, tabs, and run timers behind explicit `"use client"` boundaries. Place the session provider only as high as its consumers need it. This follows [Next.js Server and Client Components](https://nextjs.org/docs/app/getting-started/server-and-client-components).

For the initial no-login implementation, load protected workspace data through a client-side API layer after the selected client is known. This avoids duplicating tenant/session handling between server and browser. Do not read browser storage in Server Components.

Route-level `loading.tsx` handles navigation/loading boundaries; client-side fetches also need their own loading and error state. Route `error.tsx` does not replace handling failed API responses in forms.

Keep page files small: read route context and compose the feature screen. Components call feature API functions; feature API functions call the shared request client. Generic visual components have no endpoint or tenant knowledge.

```text
Route -> feature screen -> feature API -> shared request client -> FastAPI
                      -> reusable visual components
Session/tenant context -> explicit request context and permission display
```

Do not build a second agent runtime, SQL access layer, ERP HTTP client, or encryption layer in Next.js. A future server-side session proxy can own token handling, but must forward the same backend contracts rather than reimplement business logic.

## State ownership

| State | Owner | Persistence rule |
| --- | --- | --- |
| Active client | Route + validated session/tenant boundary | URL is navigation context, not authorization |
| Identity/role | Session feature using `/me` | Revalidate on login and client change |
| List filters | URL search parameters | Shareable; never include secrets or case text |
| List/detail data | Feature hook or existing query client | Key by user, client, resource, ID, and filters |
| Form drafts | Form component | Memory only; clear secret fields after save |
| Tool selection | Agent form | Preserve selected IDs across option pages |
| Test result | Saved-resource test panel | Session-only; mark stale after edits |
| Pending run | Run screen | Disable repeat submit; no automatic retry |
| Persisted run | Backend | Reload via run ID, never treat local state as history |

On client change, confirm unsaved edits if necessary, abort old read requests, reset forms and cached results, then load the new workspace. Track a request generation/client ID and discard late responses. Keying the tenant subtree by client ID helps reset component state, but does not replace stale-response checks or cache scoping.

## Build order and review checkpoints

1. **Foundation:** inspect existing packages, add visual tokens and shared shell, validate responsive navigation, render explicit loading/empty/error states.
2. **Tenant bootstrap:** wire local client directory, create/select client, `/me`, and workspace reset. Display the local-development banner.
3. **Connections:** implement create, edit, credential replacement, testing, enable/disable, and dependency-aware deletion.
4. **Tools:** implement catalog tabs, schema/path validation, response mappings, saved-tool testing, and protected internal-tool detail.
5. **Agents:** implement prompts by permission, limits, complete tool selection, update/disable, and deletion conflicts.
6. **Runs:** implement synchronous submission, all statuses, filtered history, timeline, safe output rendering, and uncertain-outcome recovery.
7. **Authenticated deployment:** integrate the existing session strategy, sign-in/refresh/sign-out, role visibility, and multi-membership handling before shared use.
8. **Verification:** use the acceptance checklist in guide 03, then run the frontend's existing typecheck, lint, tests, and production build scripts.

Mock fixtures may help design screens, but must be synthetic and visibly marked as demo data. Production screens must not silently fall back to fixtures after API failures.

## Completion criteria

- The complete client -> connection -> tools -> agent -> investigation -> result journey works against FastAPI.
- Every screen has usable narrow and wide layouts, keyboard access, and explicit request states.
- Client switching cannot leak data, selections, or delayed responses from the previous workspace.
- No credential appears in logs, cached form drafts, results, or public environment variables.
- Unsupported API features are omitted or clearly documented as future work.
- Use [guide 03](UI_03_API_WIRING.md) for exact contracts; the older combined application map in the platform plan is not the frontend implementation contract.
