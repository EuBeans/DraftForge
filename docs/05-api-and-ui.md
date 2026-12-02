# 05 — Minimal API and workspace

## REST contracts
Base /api. IDs server-generated UUIDs in application persistence; fixture entity IDs are stable strings. Return structured errors {code,message,details}. 422 invalid input, 409 stale revision or active run, 403 policy violation, 404 not found. Use server-generated paths, never accept raw file paths from UI.

| Method | Path | Purpose |
|---|---|---|
| POST | /projects | Create {name,inference_policy,drawing,requirements}; policy defaults to LOCAL_ONLY; drawing and requirements are validated and saved as the initial revision |
| POST | /drafts | Start a provider-backed first-plan draft from {name,brief,inference_policy,provider_id}; draft remains separate from projects until accepted |
| GET | /drafts/{id} | Clarification/review status, conversation, validation issues and candidate drawing |
| POST | /drafts/{id}/answer | Add an answer to a pending clarification and continue the bounded draft workflow |
| GET | /drafts/{id}/preview | Candidate SVG preview, available only while awaiting review |
| POST | /drafts/{id}/accept | Revalidate candidate and atomically create a project with revision 01 |
| POST | /drafts/{id}/discard | Discard an unaccepted draft and its preview artifacts |
| GET | /projects | List projects |
| GET | /projects/{id} | Active revision, policy, messages and status |
| POST | /projects/{id}/generate | {prompt,base_revision_id,provider_id,references?}; start one bounded run. `references` is an optional list (max 12) of entity IDs from the base revision; unknown IDs return 422 `unknown_reference` |
| POST | /projects/{id}/edits | Apply one typed manual operation to the specified base revision; validate and publish as a new immutable revision |
| GET | /runs/{id} | status, summary, errors, resulting revision ID |
| GET | /projects/{id}/revisions | Revision history |
| POST | /projects/{id}/restore | {revision_id,base_revision_id}; set active revision |
| GET | /revisions/{id}/preview | SVG |
| GET | /revisions/{id}/state | Canonical drawing and requirements for supported property inspection |
| GET | /revisions/{id}/selection-map | {revision_id,view_box,entities[{id,kind,label,outline,opening?}]}: clickable outlines in preview SVG coordinates |
| GET | /revisions/{id}/export?format=dxf|pdf | Download artifact |
| GET | /providers | Configured safe profiles, capabilities, health; no credentials |

Generate uses a simple in-process asynchronous task with 202 and polling, no external queue. Persist run status before start. On restart mark unfinished runs INTERRUPTED and preserve last committed revision. Limit one active mutation per project. Return queued/running/succeeded/needs_clarification/failed/unsupported/interrupted (the engine's `timed_out` outcome is also preserved). Optional cancellation only if safe to implement; do not pretend to cancel committed changes. For localhost-only prototype, reject nonlocal hosts/origins and protect mutating endpoints against unwanted browser requests. No unauthenticated network exposure. Run a single server worker; multiple processes are not supported.

## Single-page UI
```
┌────────────────────────────────────────────────────────────┐
│ DraftForge | Project ▼ | Local / Cloud indicator | Settings │
├───────────────────┬────────────────────────────────────────┤
│ Conversation      │ Drawing preview                       │
│                   │ Revision 02 ▼    Fit / Zoom + -        │
│ User request      │                                        │
│ Assistant result  │       Actual SVG drawing               │
│ Status: checking  │                                        │
│ Assumptions       │    PRELIMINARY — NOT FOR CONSTRUCTION   │
│                   │                                        │
│ [Prompt       ↵]  │ [Revisions]         [DXF] [PDF]        │
└───────────────────┴────────────────────────────────────────┘
```
Desktop split ~35% chat / 65% preview; responsive stacked view. Display actual generated SVG; pan/zoom, fit; safe SVG handling (generated trusted shapes only, no scripts or foreign resources; prefer image element). First plans can be described conversationally, clarified and reviewed as separate candidates before acceptance. A property inspector supports typed edits to selected existing entities; this is not a freeform CAD editor and does not add/delete or drag entities. Export enabled only for saved valid revisions. Show validation errors versus warnings separately; never use generic 'approved' for geometry checks. Show provider/model, local-only vs cloud status, assumptions and essential clarifications. Provider setting selects preconfigured server profile, not arbitrary endpoint/key. Cloud use requires explicit authorized project policy; no silent default change. Revision picker previews older revision without mutation; explicit restore updates active revision. Disable conflicting submissions while generation runs. No fabricated progress; show actual backend phase/status. On failure keep previous valid preview visible.

## M4 workspace behavior

- The React/Vite UI accepts local drawing and requirements JSON files. It reads
  their contents in the browser and sends the parsed payload to `POST /projects`;
  filesystem paths are never sent to the API.
- Project policy defaults to `LOCAL_ONLY`. Cloud authorization is an explicit
  checkbox at project creation. The provider selector only shows profiles
  returned by the local API and filters cloud profiles out for local-only
  projects.
- Run status is polled from `GET /runs/{id}`. The UI does not invent progress;
  it shows actual status, provider/model, run summary, validation errors and
  warnings. Failed runs leave the last committed preview available.
- The SVG is displayed as an image, not injected into the DOM. Revision history
  can preview older snapshots; only the explicit restore action changes the
  active revision. DXF/PDF downloads target the selected saved revision.
- The description-first setup can create a separate plan draft. Clarifications
  and a candidate preview do not create a project or revision until the user
  accepts the candidate. A typed property inspector edits supported properties
  of existing entities; successful edits create validated immutable revisions.
- The workspace stacks at narrow widths. Vite binds to loopback and proxies
  `/api` to the loopback FastAPI server; no provider credentials or arbitrary
  endpoints are handled by the browser.
- The UI uses Radix Themes components (selects, menus, callouts, buttons) with
  light and dark appearance. The default follows the operating-system setting;
  the topbar theme menu stores an explicit Light/Dark choice in browser
  `localStorage` only. Dark mode inverts the on-screen preview sheet; exported
  DXF/PDF/SVG files are unchanged.
- Entity references: on the active revision the user can click (or focus and
  press Enter/Space on) a room, wall, door, window or fixture in the preview.
  Outlines come from `GET /revisions/{id}/selection-map`, which projects the
  drawing geometry through the same render transform as the preview SVG.
  Selected entities appear as removable chips in the composer and are sent as
  `references` with the generate request. The server validates them against the
  base revision and appends a factual description of each entity (IDs,
  coordinates, sizes, host wall) to the prompt; that composed text is the stored
  user message, so history shows what the provider actually received.
  Referencing is disabled while previewing historical revisions.
