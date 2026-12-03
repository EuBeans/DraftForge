# 05 — Minimal API and workspace

## REST contracts
Base /api. IDs server-generated UUIDs in application persistence; fixture entity IDs are stable strings. Return structured errors {code,message,details}. 422 invalid input, 409 stale revision or active run, 403 policy violation, 404 not found. Use server-generated paths, never accept raw file paths from UI.

| Method | Path | Purpose |
|---|---|---|
| POST | /projects | Create {name,inference_policy,drawing,requirements}; policy defaults to LOCAL_ONLY; drawing and requirements are validated and saved as the initial revision |
| POST | /projects/{id}/inference-policy | Change {inference_policy} between runs (409 while a run is active); the change is recorded in the conversation |
| POST | /drafts | Start a provider-backed first-plan draft from {name,brief,inference_policy,provider_id}; draft remains separate from projects until accepted |
| GET | /drafts/{id} | Clarification/review status, conversation, validation issues and candidate drawing |
| POST | /drafts/{id}/answer | Add an answer to a pending clarification and continue the bounded draft workflow |
| GET | /drafts/{id}/preview | Candidate SVG preview, available only while awaiting review |
| POST | /drafts/{id}/accept | Revalidate candidate and atomically create a project with revision 01 |
| POST | /drafts/{id}/discard | Discard an unaccepted draft and its preview artifacts |
| GET | /projects | List projects |
| GET | /projects/{id} | Active revision, policy, messages and status |
| POST | /projects/{id}/generate | {prompt,base_revision_id,provider_id,references?}; start one bounded run. `references` is an optional list (max 12) of entity IDs from the base revision; unknown IDs return 422 `unknown_reference` |
| POST | /projects/{id}/edits | Apply a batch of typed manual operations and/or replacement plan rules (`requirements`) to the specified base revision; validate and publish as a new immutable revision. At least one is required; unchanged rules with no batch return 422 `no_change` |
| GET | /runs/{id} | status, summary, errors, resulting revision ID |
| GET | /projects/{id}/history | Linear timeline `{current_id,entries:[{id,label,created_at}]}`, oldest first; entries after the current one are redoable |
| POST | /projects/{id}/history/navigate | `{entry_id,base_revision_id}`; immediately activate an entry on the current timeline |
| GET | /projects/{id}/revisions | All immutable snapshots, including abandoned branches (legacy API) |
| POST | /projects/{id}/restore | `{revision_id,base_revision_id}`; activate any saved snapshot (legacy API) |
| GET | /revisions/{id}/preview | SVG |
| GET | /revisions/{id}/state | Canonical drawing and requirements for supported property inspection |
| GET | /revisions/{id}/selection-map | {revision_id,view_box,model_to_svg,entities[{id,kind,label,outline,opening?}]}: clickable outlines and the model-to-preview affine transform |
| GET | /revisions/{id}/export?format=dxf|pdf | Download artifact |
| GET | /providers | Configured safe profiles, capabilities, health; no credentials |
| GET | /catalog/blocks | Approved fixed-size furniture and equipment symbols available for placement |

Generate uses a simple in-process asynchronous task with 202 and polling, no external queue. Persist run status before start. On restart mark unfinished runs INTERRUPTED and preserve last committed revision. Limit one active mutation per project. Return queued/running/succeeded/needs_clarification/failed/unsupported/interrupted (the engine's `timed_out` outcome is also preserved). Optional cancellation only if safe to implement; do not pretend to cancel committed changes. For localhost-only prototype, reject nonlocal hosts/origins and protect mutating endpoints against unwanted browser requests. No unauthenticated network exposure. Run a single server worker; multiple processes are not supported.

History navigation changes only the active snapshot pointer and rejects stale
base IDs or active runs. A successful new manual or AI edit becomes the history
tip; if made after Undo, it clears the redo path but retains the abandoned
snapshots and exports. The tip persists across restarts. On older databases
without a tip, the latest saved descendant leaf of the active snapshot is
selected deterministically (creation time, then ID); other branches remain stored.
Navigating through the legacy restore endpoint to a snapshot outside the current
timeline selects that snapshot as the new tip.

## Single-page UI
The visual language (colour roles, palettes, typography, spacing, motion, responsive behaviour and feedback rules) is defined in [design.md](../design.md); every value resolves through [tokens.css](../tokens.css).

```
┌────────────────────────────────────────────────────────────┐
│ DraftForge | Project ▼ | Local / Cloud indicator | Settings │
├───────────────────┬────────────────────────────────────────┤
│ Conversation      │ Drawing preview                       │
│                   │ Undo  Redo            DXF  PDF         │
│ User request      │                                        │
│ Assistant result  │       Actual SVG drawing               │
│ Status: checking  │                                        │
│ Assumptions       │    PRELIMINARY — NOT FOR CONSTRUCTION   │
│                   │                                        │
│ [Prompt       ↵]  │                    Fit / Zoom + -      │
└───────────────────┴────────────────────────────────────────┘
```
From 48rem up, a resizable chat rail (20–36rem, default 24rem; drag, arrow keys, or double-click to reset) sits beside the canvas; below 48rem, Chat and Plan become tabs. Errors appear inline next to their source; toasts are reserved for background failures with no visible origin; success stays silent. Display actual generated SVG; pan/zoom, fit; safe SVG handling (generated trusted shapes only, no scripts or foreign resources; prefer image element). First plans can be described conversationally, clarified and reviewed as separate candidates before acceptance. The typed inspector edits supported properties or deletes selected entities. Canvas tools move catalog/custom fixtures and wall-hosted openings; the Add item form creates walls, rooms, doors, windows, annotations and custom rectangular fixtures; the Dimension tool creates independent endpoint-based dimensions. This is a bounded 2D editor, not a freeform CAD workstation. Export enabled only for saved valid drawings. Show validation errors versus warnings separately; never use generic 'approved' for geometry checks. Show provider/model, local-only vs cloud status, assumptions and essential clarifications. Provider setting selects preconfigured server profile, not arbitrary endpoint/key. Cloud use requires explicit authorized project policy; no silent default change. Drawing changes appear in the chat thread as one-line events (for example "Edited door: door entrance · offset 4200 mm", "Undid: …", "Redid: …"); consecutive events collapse to the latest one with a count and expand on demand. There is no separate history panel. Disable conflicting submissions during navigation, saves and generation. No fabricated progress; show actual backend phase/status. On failure keep the previous valid preview visible and offer a workspace reload.

## M4 workspace behavior

- The React/Vite UI accepts local drawing and requirements JSON files. It reads
  their contents in the browser and sends the parsed payload to `POST /projects`;
  filesystem paths are never sent to the API.
- Project policy defaults to `LOCAL_ONLY`. Cloud authorization is an explicit
  checkbox at project creation, or later an explicit "Allow cloud for this
  project" button shown when a cloud model is picked in the chat box ("Make
  local-only" reverses it). The provider selector shows every profile returned
  by the local API, labelled local or cloud; a cloud pick keeps the composer
  locked until the project allows cloud. Provider health refreshes
  automatically (window focus, menu open, every 30 s).
- Run status is polled from `GET /runs/{id}`. The UI does not invent progress;
  it shows actual status, provider/model, run summary, validation errors and
  warnings. Failed runs leave the last committed preview available.
  A finished run card has a collapsed "N model calls · M tool calls" disclosure
  listing the recorded step trace, with rejected tool calls highlighted. Runs
  that stopped on a budget, deadline, output limit or export failure offer
  **Try again**, which resends the original request (never a nested retry
  prompt); validation failures offer **Ask AI to resolve**.
- The SVG is displayed as an image, not injected into the DOM. Undo/Redo
  immediately activate the neighbouring saved drawing; DXF/PDF downloads follow it.
  Undo uses Ctrl/Cmd+Z; Redo uses Ctrl/Cmd+Shift+Z or Ctrl+Y. Keyboard shortcuts
  do not intercept native Undo/Redo in editable fields. A new successful edit
  after Undo clears Redo without deleting saved snapshots.
- The description-first setup can create a separate plan draft. Clarifications
  and a candidate preview do not create a project or revision until the user
  accepts the candidate. The typed property inspector edits supported
  properties and deletes selected entities; invalid geometry or dependency-
  breaking deletes are rejected by the backend. Custom fixtures expose their
  name, category, rectangular footprint, position, rotation and room assignment.
  Fixture inspectors can create copies, mirror copies across the building
  centerlines, or make a linear array; the resulting entities are validated as
  one atomic edit. Room inspectors edit orthogonal outlines, line styles and
  fills; wall inspectors edit continuous/dashed line style. Automatic room
  splitting remains limited to rectangular host rooms.
  Doors/windows expose width and wall offset; height is not represented in this
  2D model. Dimensions expose explicit endpoints and offset, with measured
  length shown as derived data.
- The workspace stacks at narrow widths. Vite binds to loopback and proxies
  `/api` to the loopback FastAPI server; no provider credentials or arbitrary
  endpoints are handled by the browser.
- The UI uses Radix Themes components (selects, menus, callouts, buttons) with
  light and dark appearance. The default follows the operating-system setting;
  the topbar theme menu stores an explicit Light/Dark choice in browser
  `localStorage` only. Dark mode inverts the on-screen preview sheet; exported
  DXF/PDF/SVG files are unchanged.
- Entity references: on the active revision the user can click (or focus and
  press Enter/Space on) a room, wall, door, window, fixture, annotation or
  dimension in the preview.
  Outlines come from `GET /revisions/{id}/selection-map`, which projects the
  drawing geometry through the same render transform as the preview SVG.
  Selected entities appear as removable chips in the composer and are sent as
  `references` with the generate request. The server validates them against the
  base revision and appends a factual description of each entity (IDs,
  coordinates, sizes, host wall) to the prompt; that composed text is the stored
  user message, so the conversation shows what the provider actually received.
- Canvas editing: Move drags catalog/custom fixtures and slides doors/windows
  along their host walls; Inspect opens the property inspector. The Components
  palette places approved catalog symbols. Add drawing item creates walls,
  rooms, openings, annotations and custom rectangular fixtures using numeric
  dimensions/coordinates; custom fixtures can alternatively be positioned by
  clicking the plan. The Dimension tool captures two plan points and creates a
  separate dimension annotation; its offset can be edited in the inspector.
  Every action is submitted to the existing manual-edit endpoint and becomes a
  revision only after validation and export. Invalid geometry, locked
  requirements, stale revisions and active runs are rejected without changing
  the prior drawing. Canvas editing is unavailable while history navigation or
  another mutation is active.
