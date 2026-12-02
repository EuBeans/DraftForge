# 06 — Implementation plan and test gates

Do not implement all phases at once. Prior estimates of 10–15 developer days plus provider integration are unvalidated; revise after the offline slice and actual client drawings. Prioritize evidence over calendar commitments.

## M0 — Repository and contracts
Initialize Python package, pinned dependencies, tests, fixture paths, README, gitignore, config (no secrets). Implement Pydantic models matching JSON contracts; check schema consistency with fixture and add basic tests. Set up local run commands. No live inference or UI.
Gate: fixture loads; invalid schemas fail; clean environment can run test command.

## M1 — Offline CAD vertical slice (first deliverable)
Implement geometry and deterministic validator, fixed block catalog, DXF generator and SVG/PDF renderer. CLI e.g. `python -m app.cli generate --input fixtures/restaurant-basic.json --output-dir artifacts/demo` (adapt paths to actual layout). Generate real sample files; audit/reload DXF; verify units, dimensions, blocks, layers, openings, labels and disclaimer. Visual inspect preview. Implement revision operation in fixtures; preserve IDs and unaffected entities; invalid operation must roll back. Use no AI calls, no external data.
Gate: pytest passes, outputs physically exist and parse, sample drawing visual reviewed, positive/negative fixtures pass. State actual AutoCAD verification outstanding unless performed.

## M2 — Bounded agent and provider abstraction
Implement normalized message contracts, fake adapter, tool registry and state machine, policy checks, budgets and structured errors. Test initial generation, correction, clarification, malformed arguments, hallucinated tool, timeout, local-only cloud rejection and fail-without-commit. Then implement Anthropic and Ollama adapters; contract tests mock provider HTTP/native responses. Verify live credentials/models only when supplied/authorized. Benchmark same requests, no provider-specific domain logic.
Gate: fake CI passes; report separate live tests and blockers for each provider. Do not claim local capability without actual model run.

## M3 — Persistence and HTTP API
Implement SQLite repository, atomic commits/artifacts, immutable revision snapshots, restart handling, one active run, stale-base rejection, restore, exports and provider list. Integration tests: failed run leaves old revision intact, concurrent/stale write fails, restore works, artifacts match snapshot. Localhost config and safe defaults.
Gate: API integration tests pass; end-to-end generation via fake provider; no secrets exposed.

## M4 — Single-page web UI
React/Vite split workspace with chat, preview, zoom, revision picker, export, safe provider selection and status. No dashboard/toolbar. Implement loading and error states. Test key flows; verify actual preview corresponds to active revision. Docker Compose and run guide (include local model connectivity instructions, no hardware assumptions).
Gate: local UI demo from request through export and restore; safe provider policy enforced by backend; frontend tests and build pass.

Implementation evidence (2026-12-01): the React/Vite workspace, local JSON setup, explicit cloud authorization, provider and policy selection, run polling, revision selection/restore controls, safe SVG preview, and DXF/PDF exports are implemented. Frontend lint, tests (3 passed), and production build pass. Browser checks previously confirmed the preview and responsive layout at 320, 375, 414, and 768 px; a local smoke confirmed SVG, DXF, and PDF responses from a synthetic project.

UI refinement evidence (2026-12-01): the workspace was moved onto Radix Themes with system/light/dark appearance, and the preview gained click-to-reference entities (`GET /revisions/{id}/selection-map`, `references` on generate). Backend tests 79 passed; frontend lint, `tsc -b`, tests (4 passed) and production build pass. Headless-browser checks confirmed overlay alignment with the rendered SVG in both themes, styled Select menus, and no horizontal overflow at 320, 375, 414 and 768 px. Reference prompts are covered by mocked-provider tests only.

Gate status: incomplete. No provider is configured, so actual generation and restore have not been verified end-to-end. The local smoke does not count as a successful AI run; keep the gate open until a configured provider enables a run, restore, and export walkthrough.

### Approved sketch-to-CAD extension (planned, not implemented)

The approved V0.1 extension accepts one PNG/JPEG sketch or PDF, asks for
essential dimensions rather than inventing scale, and keeps local inference as
the default with explicit cloud authorization. It reuses the bounded
clarification/review/accept flow and existing rectangular building-plan
geometry; it does not add arbitrary CAD or compliance certification. The
complete architecture, upload limits, provider serialization, security
requirements, test plan and acceptance criteria are recorded in
[07-sketch-to-cad-plan.md](07-sketch-to-cad-plan.md). No sketch-to-CAD code has
been implemented or live-tested yet.

## M5 — Client-representative benchmark and decision
Obtain authorized/sanitized building floor plans and source instructions across the intended home, office, shop and restaurant use cases. Test at least five drafting tasks + five revisions using the same prompt/constraints for each provider. Compare exact dimensions, entities, room counts, edit preservation, geometric errors, retries, latency, usage/cost, machine hardware and manual drafting time. Open exported DXFs in actual target AutoCAD version, edit a wall/door/block/dimension, verify units and plots. Have qualified staff review conceptual outputs; no permit or construction claims. Decide whether the supported floor-plan scope and fixed-size catalog meet user needs and whether a local model passes the quality gate. Do not broaden to arbitrary CAD without explicit approval.

## Acceptance tests
| ID | Test | Expected |
|---|---|---|
| T01 | Baseline fixture schema + geometry | Pass implemented checks |
| T02 | Opening exceeds wall length | Reject, previous state intact |
| T03 | Unknown wall reference | Reject |
| T04 | Block outside building or overlapping another block | Reject |
| T05 | Explicit footprint dimension mismatch | Reject |
| T06 | Move entrance on same wall | Stable IDs; only intended changes; dependent rendered geometry changes |
| T07 | DXF audit + reload | No fatal errors; editable entities and correct units |
| T08 | SVG and PDF output | Parse, matching content, readable disclaimer |
| T09 | Model malformed tool call/unknown tool | Structured error, no unsafe execution |
| T10 | Repairable geometry error | Bounded correction succeeds in fake-agent test |
| T11 | Exhausted corrections or timeout | No revision committed |
| T12 | LOCAL_ONLY attempts Anthropic | Denied before inference call |
| T13 | Ollama unavailable | Fail, no cloud fallback |
| T14 | Provider switching between runs | Same domain/tools, no native transcript leakage |
| T15 | Concurrent/stale revision write | Conflict, no overwrite |
| T16 | Restore previous revision | Correct preview and export |
| T17 | Actual AutoCAD open/edit test | Manual verification required |
| T18 | Live model benchmark | Report results, no guaranteed pass |

## Report format for each milestone
Implemented; files changed; commands executed; tests passed/failed/skipped; actual artifacts; security considerations; assumptions/blockers; next gate. Do not confuse successful fake-provider tests with model quality.
