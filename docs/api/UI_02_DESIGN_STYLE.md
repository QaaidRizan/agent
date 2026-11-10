# 02 - UI design style and screen specifications

Extension: the [audit trail screen](AUDIT_TRAIL.md) uses this same shell, tables,
filters, and JSON panels, with an admin-only Audit trail navigation item.

Frontend implementation guide for the ERP Agent Platform. Prepared 2026-10-21.

Companion files: [Project structure](UI_01_PROJECT_STRUCTURE.md) and [API wiring](UI_03_API_WIRING.md).

## Visual direction

Build a calm, practical enterprise workspace for configuring ERP agents and investigating invoice discrepancies. Use a light slate background, white panels, dark readable text, and blue primary actions. Give evidence and configuration fields more space than decorative visuals.

Use the product name **ERP Agent Platform** in the shell and **Invoice Investigator** for the first agent use case. An investigation is an independent case, not a persistent chat thread. Keep labels concrete: Connections, Tools, Agents, Runs, Case details, Result, Execution steps.

Use the frontend's existing component system if it has one. This guide does not require installing a component library, custom font, chart library, or editor package.

## Design tokens

| Token | Value | Use |
| --- | --- | --- |
| Canvas | `#F8FAFC` | Page background |
| Surface | `#FFFFFF` | Panels, inputs, dialogs |
| Text | `#0F172A` | Titles and main content |
| Muted text | `#475569` | Help text, secondary labels |
| Divider | `#E2E8F0` | Panel borders and table separators |
| Control border | `#64748B` | Input outlines with stronger contrast |
| Primary | `#2563EB` | Main action and focus ring |
| Primary hover | `#1D4ED8` | Hovered primary action |
| Primary soft | `#EFF6FF` | Active navigation and informational panels |
| Success | `#166534` on `#F0FDF4` | Successful test / succeeded run |
| Warning | `#92400E` on `#FFFBEB` | Limits, timeouts, development banner |
| Danger | `#B91C1C` on `#FEF2F2` | Errors and destructive actions |
| Neutral | `#475569` on `#F1F5F9` | Disabled or unknown states |

Do not use the pale divider color as the only visible input boundary. Check actual contrast after integrating with existing themes. Status text must remain understandable without color.

Use the existing sans-serif stack, with system fonts as fallback. JSON, identifiers, and tool names use monospace. Use tabular numerals for durations, timestamps, and token counts.

| Element | Typography / dimensions |
| --- | --- |
| Page title | 24px / 32px, weight 600 |
| Section heading | 16px / 24px, weight 600 |
| Body and table text | 14px / 22px, weight 400 |
| Field label | 14px / 20px, weight 500 |
| Supporting metadata | 12px / 18px; not for essential long text |
| Form fields | Minimum 44px high; 16px text on narrow screens |
| Buttons | Minimum 44px high; 16px horizontal padding |
| Table rows | At least 48px high |
| Panel corners | 8px |
| Dialog corners | 12px |
| Main spacing | 4, 8, 12, 16, 24, 32px |
| Content width | Maximum 1440px for lists; approximately 880px for forms |

## Tailwind implementation

Keep the Tailwind major version already installed. For a v4 project, these tokens can be placed after its existing Tailwind import in `globals.css`; do not duplicate the import. The `@theme` directive makes named utilities available. See [Tailwind theme variables](https://tailwindcss.com/docs/theme).

```css
/* Tailwind v4 example: merge into the frontend's existing globals.css. */
@import "tailwindcss";

@theme {
  --color-canvas: #f8fafc;
  --color-surface: #ffffff;
  --color-ink: #0f172a;
  --color-muted: #475569;
  --color-divider: #e2e8f0;
  --color-control: #64748b;
  --color-brand: #2563eb;
  --color-brand-hover: #1d4ed8;
  --color-brand-soft: #eff6ff;
  --radius-panel: 0.5rem;
}
```

For Tailwind v3, map the same names under the existing `theme.extend.colors` and `theme.extend.borderRadius` configuration and keep that project's existing CSS directives. The utility examples below can then use the same token names. Do not mix the v4 theme syntax into a v3 setup or upgrade dependencies just for these documents.

Suggested class recipes, adapted to existing component variants:

```text
Canvas:
  min-h-screen bg-canvas text-ink

Panel:
  rounded-panel border border-divider bg-surface p-6

Primary button:
  inline-flex min-h-11 items-center justify-center gap-2 rounded-lg
  bg-brand px-4 py-2 text-sm font-medium text-white hover:bg-brand-hover
  focus-visible:outline-2 focus-visible:outline-offset-2
  focus-visible:outline-brand disabled:cursor-not-allowed disabled:opacity-50

Input:
  min-h-11 w-full rounded-lg border border-control bg-surface px-3 py-2
  text-base md:text-sm focus-visible:outline-2
  focus-visible:outline-offset-2 focus-visible:outline-brand

Content grid:
  grid grid-cols-1 gap-6 xl:grid-cols-[minmax(0,1fr)_360px]
```

Use complete literal class strings for status variants. Avoid building class names from API strings such as `bg-${status}-100`. All user content is text, never CSS or markup instructions.

## Application shell

Desktop: 240px sidebar, 64px top bar, 24px main padding. Keep the client selector visible in the top bar on every workspace screen. Sidebar order: Overview, Connections, Tools, Agents, Runs. Put Clients above the workspace section for local development and authenticated platform admins.

The top bar shows the selected client name, local-development mode when applicable, and account actions only in authenticated mode. Never label a local session as platform administrator: the local identity is tenant admin with restricted internal-prompt access.

```text
+----------------------+-----------------------------------------------------+
| ERP Agent Platform   | Client: Acme Traders [v]              Local dev      |
|                      +-----------------------------------------------------+
| Clients              | Acme Traders / Agents / Invoice Investigator        |
| -------------------- |                                                     |
| Overview             | Invoice Investigator                 [Run agent]    |
| Connections          | Inspect invoice differences with supporting data.  |
| Tools                |                                                     |
| Agents  [active]     | +---------------------------+ +------------------+  |
| Runs                 | | Configuration             | | Selected tools   |  |
|                      | | Name, model, instructions | | ERP + internal   |  |
|                      | | Limits                    | | Availability     |  |
|                      | +---------------------------+ +------------------+  |
+----------------------+-----------------------------------------------------+
```

Local mode displays a persistent compact banner: **Local development - login disabled.** Add supporting text in setup/help: **Use authentication before sharing this deployment.** UI mode comes from deployment configuration and must match the backend.

Below 1024px, replace the fixed sidebar with an accessible menu drawer. Below 768px, stack all form/run columns, reduce main padding to 16px, and allow page actions to wrap. Keep table scrolling inside a labeled region; the page itself should not scroll sideways. Check 375px, 768px, 1280px, and 1440px widths.

## Shared component behavior

| Component | Required behavior |
| --- | --- |
| Page header | Breadcrumb, title, short description, one main action |
| Button | Clear verb; pending label; prevent duplicate submission |
| Form field | Visible label, required indicator, help text, inline error |
| Table | Semantic headers, explicit row links/actions, empty and loading states |
| Status badge | Text plus optional icon; consistent color mapping |
| Empty state | Explain what is missing and offer an allowed next action |
| Error panel | Safe error, recovery action, retained non-secret form values |
| Confirmation dialog | Resource name, exact effect, cancel and specific confirm action |
| JSON panel | Monospace escaped text, wrapping/scrolling, accessible expand control |
| Toast/status message | Short success feedback; never the only place an error appears |
| Tool picker | Group by scope, retain selections during pagination, show disabled status |

Use existing accessible primitives or native elements. Dialogs need focus containment, Escape handling, and focus return. Prefer native `details`/`summary` for simple JSON disclosure. Do not make a clickable table row the only navigation method.

## Screen specifications

### Client directory and workspace overview

Directory columns: name, enabled state, created date, Open workspace. Create client needs one name field. Disabled clients cannot be selected for tenant operations. Authenticated regular users see authorized memberships rather than calling the admin-only client directory endpoint.

Overview contains a setup checklist and saved-record summaries. The local checklist is Connection -> Tools -> Agent -> First investigation. In authenticated admin mode, add optional Add existing member. Its dialog takes a user UUID and role; there is no email invitation flow.

Show `Loaded: N` when only part of a paginated list is fetched. Run history is ordered newest first by start time, with UUID as a stable tie-breaker. No invented charts, success percentages, costs, or organization totals.

### Connections

List columns: name, base URL, authentication type, credential configured, enabled, updated date, actions. A stored credential is separate from a successful connection test.

Form sections: Connection details, Authentication, and (after save) Test connection. Authentication type changes the visible fields: header name for API key, username/password for basic, token for bearer. Show **Credential stored** and a blank **Replace credential** input when editing. Never load masking characters into the submitted value.

Testing needs a saved connection and relative path. Show result text, HTTP status if present, duration, and safe error. After edits, display **Save changes before testing** and mark previous feedback stale. Deletion conflicts should direct the user to tools that reference the connection.

### Tools

Use Client tools and Internal tools tabs. Internal tools have a **Developer managed** badge and read-only definition. Permitted users may test/select them; no role gets edit/delete controls for global internal tools.

Client form sections: Basics, Connection and GET path, Input schema, Response fields. Use a plain monospace textarea for JSON unless an editor is already installed. Help text must show a small valid schema and the supported mapping notation from guide 03.

The saved-tool test panel accepts an input JSON object. Result panel shows `ok`, duration, optional HTTP status, returned JSON, and truncation notice. A 200 response can still be a failed test. Do not show a green success badge based only on the HTTP code.

### Agents

Use one editor page with Basics, Business instructions, Selected tools, and Execution limits. On wide screens place tool selection beside the main form; on narrow screens place it below prompts. Use a normal footer save action or a sticky footer that does not cover focused fields.

Show the prompt order as a compact read-only sequence: **Platform rules -> Internal prompt -> Business instructions -> Case details**. Local mode and ordinary client roles see **Platform-managed instructions** instead of private prompt content. Only authenticated platform admins get an internal-prompt editor. Platform rules never have an editor.

Show iteration default 8 and timeout default 60 seconds with exact allowed ranges from guide 03. Model options come from deployment configuration; do not fabricate a model catalog. Warn when selected tools/connections are disabled. Preserve assignments that have not appeared in the current option page.

### Run investigation

```text
Run investigation                                  Invoice Investigator
+---------------------------------+---------------------------------------+
| Case details                    | Result                                |
| Invoice ID (optional)           | Before submit:                        |
| [ INV-1042                    ] | "Submit a case to begin."             |
|                                 |                                       |
| What should be investigated?    | Pending: elapsed time + waiting state |
| [ Invoice total looks wrong.  ] |                                       |
| [                             ] | Finished: actual status and output    |
|                                 | Evidence stays in returned output.    |
| Advanced: context key/values    |                                       |
| Client / model / limits        | [View execution steps]                |
| [Run investigation]            |                                       |
+---------------------------------+---------------------------------------+
```

The input panel is approximately 40% of desktop width; output is 60%. Stack input before output on mobile. A long pending request shows **Running investigation** and elapsed time. Do not invent percentages, live tool activity, or a Cancel run action.

On completion, display returned output safely with preserved whitespace. The headings Root cause, Evidence, Suggested fix, and Confidence are a prompt convention, not guaranteed JSON fields. Render the complete original text if it does not match that convention. Do not extract a guessed confidence or recalculate invoice values.

Show partial output alongside failure/limit/timeout diagnostics if provided. **Run again** prepares a new case; it does not submit automatically. An uncertain network outcome gets **Outcome unknown. Check run history before starting again.**

### Run history and execution detail

History filters: agent, status, from, to. Columns: start time, agent, status, duration, input tokens, output tokens, Open. Provide Load more, not numbered pagination. Search, if added only in the UI, must be labeled **Search loaded rows**.

Detail has Result, Case details, and Execution steps sections. Include model, times with visible timezone, usage, and error. Timeline rows follow `seq` and show `loop_no`, type, tool name, duration, and error state. Expanded rows show returned input/output JSON and **Output truncated** when reported. Do not label logs as private model reasoning.

## Status and request states

| State | Label / treatment |
| --- | --- |
| Initial read | Layout-shaped skeleton; no invented data |
| Empty list | Helpful next action, limited by permissions |
| Read failure | Error panel with retry; never an empty-list message |
| Saving | Disable the relevant action, retain form layout |
| `running` | Blue / Running |
| `succeeded` | Green / Succeeded |
| `failed` | Red / Failed with saved diagnostics |
| `max_steps` | Amber / Iteration limit reached |
| `timeout` | Amber / Timed out |
| Disabled record | Neutral / Disabled |
| Untested or reloaded test state | Neutral / Test status unknown |
| 403 | Access denied with a safe route back |
| 404 | Resource not found or unavailable |

## Accessibility and content checks

- Give every page one primary heading and a skip link to main content.
- Associate field errors/help with `aria-describedby`; set `aria-invalid` for invalid fields.
- Announce saves and run completion through a polite live region; do not announce every timer tick.
- Move focus to an error summary or first invalid field after failed validation.
- Preserve visible focus, keyboard ordering, and 44px touch targets for primary controls.
- Respect reduced motion; use only brief color/opacity transitions where useful.
- At 200% zoom, keep controls visible, wrap long URLs/IDs, and contain wide JSON/tables.
- Render API errors, model output, prompts, and ERP strings as escaped text. No raw HTML injection.
- Keep explanations beside difficult inputs; use tooltips only for supplementary information.
- Confirm real contrast and keyboard behavior in the implemented UI; these documents are specifications, not a completed accessibility audit.
