# 02 — System architecture

## Architecture pattern
Modular monolith: React SPA + one FastAPI application + SQLite/local artifacts. Optional separately running Ollama server; external Anthropic API only when authorized. No microservices, brokers or model-specific workflows.

```mermaid
flowchart TD
 U[Owner] --> UI[React workspace]
 UI --> API[FastAPI application]
 API --> RUN[Bounded agent orchestrator]
 API --> REPO[Project and revision repository]
 RUN --> LLM[LLMProvider protocol]
 LLM --> A[Anthropic adapter]
 LLM --> O[Ollama adapter]
 A --> CLOUD[Anthropic cloud API]
 O --> LOCAL[Verified local inference server]
 RUN --> TOOLS[Allowlisted CAD tools]
 TOOLS --> DOMAIN[Canonical drawing model]
 DOMAIN --> VAL[Deterministic geometry and requirement checks]
 VAL -->|errors| RUN
 VAL -->|valid| CAD[DXF generator and renderer]
 CAD --> REPO
 REPO --> DISK[SQLite and local artifacts]
```

## Stack
- Python 3.12 (verify dependency compatibility), FastAPI, Pydantic v2, Shapely, ezdxf; use ezdxf drawing add-on SVG and PDF rendering with supported backend dependencies; pin tested versions.
- Anthropic official Python SDK; Ollama native HTTP API or official client; provider-neutral internal contract.
- React + TypeScript + Vite, Tailwind optional; SVG viewer with pan/zoom, native fetch; avoid a CAD editing framework.
- SQLite with SQLAlchemy (simple migrations, no external DB); pytest, Vitest for useful UI tests.
- Docker Compose after offline development; local native Ollama may be outside Compose. Configured endpoint must be reachable from backend container (container localhost is not host localhost).

## Logical modules
```
backend/app/
  main.py, config.py
  api/             # HTTP transport, request validation
  application/     # project/drawing services, run coordinator
  agent/           # state machine, prompt/context, tool dispatcher
  llm/             # protocol, normalized schemas, factory
    providers/     # anthropic.py, ollama.py
  tools/           # typed tool inputs, handlers, registry
  domain/          # drawing entities, operations, requirements
  geometry/        # pure geometry, placement, hosted openings
  validation/      # deterministic issues and invariant checks
  cad/             # DXF generation, block catalog, render, audit
  persistence/     # SQLite, atomic revision/artifact persistence
backend/tests/
frontend/src/
  components/      # Chat, DrawingViewer, RevisionHistory
  api/, hooks/, App.tsx
assets/blocks/, assets/templates/
fixtures/, contracts/, docs/
```

## Dependency rules
Domain and geometry never import provider SDKs, HTTP, or persistence. CAD reads validated canonical data; no model calls. Agent depends on `LLMProvider`, tool registry and validator contracts. Adapter converts provider-specific messages and tool calls; SDK-specific objects never leak to domain or API. Application services own persistence and commit decisions. Frontend cannot call inference provider directly.

## Storage
Projects(id, name, active_revision_id, history_tip_revision_id, inference_policy, created_at); messages(id, project_id, role, content, created_at); revisions(id, project_id, parent_revision_id, drawing_json, requirements_json, history_label, created_at); agent_runs(id, project_id, base_revision_id, resulting_revision_id nullable, status, provider, model, sanitized_log, usage, created_at). Store generated exports under server-assigned project/revision IDs. SQLite foreign keys, bounded transactions; only one active mutation per project. Commit files via staged directory + rename and DB transaction; clean or reconcile orphaned artifact directories after failures. Reject stale base revision with 409. Never modify committed revision content; history navigation points the active revision at an existing revision. The history tip defines the redo path; a new committed edit moves the tip without deleting abandoned snapshots. Derive all outputs from the same snapshot.
