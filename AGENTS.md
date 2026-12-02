# DraftForge — Coding agent instructions

You are implementing DraftForge V0.1, a local-first, provider-independent AI-assisted 2D CAD drafting prototype for a restaurant construction company. The owner wants usable drawings and conversational revisions, not a CAD workstation or a broad construction platform.

## Read first
1. `README.md` — objective and handoff instructions.
2. `docs/01-product-scope.md` — hard scope boundaries.
3. `docs/02-architecture.md` — module boundaries and stack.
4. `docs/03-agent-and-providers.md` — provider contracts, agent loop and security.
5. `docs/04-drawing-and-cad.md` — canonical model, geometry conventions and exports.
6. `docs/05-api-and-ui.md` — minimal API and workspace.
7. `docs/06-implementation-plan.md` — ordered milestones and acceptance gates.
8. `contracts/drawing.schema.json`, `contracts/operations.schema.json`, and `fixtures/` — proposed initial contracts and deterministic tests.

## Working rules
- Inspect the existing repository first. If empty, initialize a modular monolith. Do not overwrite unrelated work.
- Start with milestone M0/M1. Build a deterministic CAD vertical slice before adding any AI dependency or frontend.
- Keep the canonical drawing JSON as the source of truth; DXF, SVG and PDF are derived artifacts.
- Python engine must work with no model, internet or AutoCAD installation. No fake geometry, mocked exports presented as real, or fabricated test results.
- All mutations run against a working copy; validate and audit actual exports before committing immutable revisions.
- Use one orchestrator and a narrow tool registry. Provider adapters are infrastructure, not agents. Support Anthropic and local Ollama; no automatic cloud fallback, no provider-specific imports in the agent/domain/CAD modules.
- Use configurable model IDs; verify currently available models and native SDK/API behavior with official documentation during implementation. Do not hardcode speculative model IDs or assume local model tool support.
- Never execute AI-generated code or shell commands as application features. No unrestricted filesystem/network tools exposed to the LLM.
- Use synthetic fixtures until explicit permission for real client data. Default to localhost. Do not silently send local-only project data to any cloud provider.
- All drawings are preliminary and not for construction. Do not claim regulatory compliance or professional design approval.
- Prefer straightforward code, typed contracts, clear errors and reproducible tests over abstractions beyond the specified provider interface.
- Do not add features outside V0.1. If blocked, document the blocker and implement the smallest testable alternative inside scope. Do not skip failing acceptance gates.

## First deliverable
Implement the offline fixture -> canonical model -> deterministic validation -> editable DXF + SVG + PDF pipeline. Include a CLI, automated tests, README run commands and actual sample exports. Report what was implemented, tests executed/results, known limitations and next milestone. Do not start a web UI or live AI integration until this gate passes.
