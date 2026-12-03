# DraftForge V0.1 — offline CAD and scripted workflow

M0/M1 turn an explicit rectangular floor plan into an editable R2013 DXF in
millimetres, an SVG preview and a single A4 landscape PDF. M2 adds a bounded,
fixture-backed workflow; M3 adds a localhost-only FastAPI service, SQLite
project/revision history and asynchronous runs. The JSON snapshot is the source
of truth. **PRELIMINARY — NOT FOR CONSTRUCTION.**

## Run from the checkout

Use Python 3.12, `uv` and the DejaVu Sans font. The one-time dependency restore
may contact the Python package index; it does not transmit drawings. On an
offline machine use an already populated uv cache (`uv sync --offline --locked`).
From the repository root:

```sh
cd backend
uv sync --locked --python 3.12
uv run --offline --locked pytest -q

uv run --offline --locked python -m app.cli generate \
  --input ../fixtures/restaurant-basic.json \
  --requirements ../fixtures/requirements.json \
  --output-dir ../artifacts/baseline

uv run --offline --locked python -m app.cli generate \
  --input ../artifacts/baseline/drawing.json \
  --requirements ../artifacts/baseline/requirements.json \
  --operations ../fixtures/move-entrance.json \
  --output-dir ../artifacts/moved-entrance

uv run --offline --locked python -m app.cli run-scripted \
  --input ../fixtures/restaurant-basic.json \
  --output-dir ../artifacts/scripted-entrance
```

Use a **new output directory** on each run. Without `--requirements`, the CLI
uses the synthetic restaurant requirements (it never infers constraints).
Each bundle contains `drawing.json`, `requirements.json`, `drawing.dxf`,
`preview.svg` and `drawing.pdf`. Ready-to-open examples:
[baseline](samples/baseline/) and [entrance revision](samples/moved-entrance/).

## M2 offline workflow demonstration

`run-scripted` runs the provider-neutral protocol, allowlisted typed tools,
geometry correction loop and real export pipeline. The fixture deliberately
proposes an entrance beyond its host wall, receives the validator's error,
then supplies the corrected entrance edit. The coordinator accepts only the
validated final drawing and publishes its DXF/SVG/PDF bundle atomically. Model
calls, tool calls and correction rounds are reported by the CLI.

**This is a test harness, not an AI model.** Its predetermined script ignores
the prompt; changing the prompt does not change the edit. The example verifies
orchestration and safety behavior, not natural-language understanding or model
quality. See the [scripted run](samples/scripted-entrance/) artifacts.

The internal async provider protocol keeps ordered typed messages, tool calls,
tool results, per-model capabilities, optional usage and health status. The
orchestrator caps model/tool/operation counts, output size, deadline and
geometry correction rounds. Unknown tools and malformed arguments are rejected;
only six deterministic CAD tools are exposed. A failed, timed-out or rejected
run does not publish artifacts or mutate its input snapshot. There is no
automatic provider fallback.

## Provider layer (adapters implemented, not live-verified)

One provider is fixed per run, built from server-side environment variables only:

```bash
# Local (default policy LOCAL_ONLY)
export AI_PROVIDER=ollama AI_MODEL=<installed-tool-capable-model>
export OLLAMA_BASE_URL=http://127.0.0.1:11434   # optional; loopback only
# or a local vLLM server (OpenAI-compatible API, started with --enable-auto-tool-choice):
# export AI_PROVIDER=vllm AI_MODEL=<served-model-name> VLLM_BASE_URL=http://127.0.0.1:8000
# export VLLM_ENABLE_THINKING=1   # optional; Qwen thinking is off by default
uv run --offline --locked python -m app.cli provider-health
uv run --offline --locked python -m app.cli run --input ../fixtures/restaurant-basic.json \
  --prompt "Move the entrance 1 m left along the same wall." --output-dir ../artifacts/live-run

# Cloud (only with written authorization; requires --allow-cloud on every command)
export AI_PROVIDER=anthropic AI_MODEL=<verified-Claude-model-id> ANTHROPIC_API_KEY=<secret>
# For OpenAI, see the direnv setup below.
uv run --locked python -m app.cli provider-health --allow-cloud
```

To offer several providers in the web chat box at once, list them in `AI_PROVIDERS`
and give each its own model, for example
`AI_PROVIDERS=vllm,openai VLLM_MODEL=qwen3.8-27b OPENAI_MODEL=gpt-4.1`
(`AI_PROVIDER`/`AI_MODEL` alone still configure a single provider). CLI commands use
the first entry of `AI_PROVIDERS` unless you pass `--provider <id>`. The chat box lists every configured provider with its local or
cloud class and refreshes health automatically (on window focus, when the menu
opens and every 30 s). Picking a cloud model on a local-only project locks the
composer until you press **Allow cloud for this project**; **Make local-only**
reverses it. Both changes are recorded in the project conversation, and the
server still enforces the policy on every run.

- [Ollama adapter](backend/app/llm/providers/ollama.py): native `/api/chat` with
  tools. The endpoint must be plain `http://` loopback without a path. Proxy environment
  variables are ignored and redirects are not followed. `:cloud`/`-cloud` tags
  and models reported as remote are refused. The model reports no tool capability
  until `/api/show` confirms that it is installed and advertises `tools`;
  `run` always performs this check first. Tool calls get stable internal IDs.
  Arguments that are not a JSON object are returned to the model as a structured
  input error, never executed.
- [vLLM adapter](backend/app/llm/providers/vllm.py) (**user-approved local addition**):
  OpenAI-compatible `/v1/chat/completions` with `tool_choice=auto` over plain `httpx` (no SDK).
  It uses the same loopback-only endpoint rules as Ollama, ignores proxy variables and
  follows no redirects. `provider-health` first checks that `/v1/models` serves
  `AI_MODEL`, then sends a 1-token tool probe that vLLM rejects unless it was started
  with `--enable-auto-tool-choice`. Tool calls get stable internal IDs (`vllm_call_N`).
  `reasoning_content` is never exposed. Qwen thinking is turned off with
  `chat_template_kwargs.enable_thinking=false` unless you set `VLLM_ENABLE_THINKING=1`.
- [Anthropic adapter](backend/app/llm/providers/anthropic.py): official SDK
  (`anthropic==2.15.0`), Messages API tool use. The key and the official base URL are
  passed explicitly, so SDK profiles, config files and `ANTHROPIC_BASE_URL` are
  not consulted. SDK tracing is disabled and retries are bounded (2). Rate limit,
  timeout, authentication, refusal, max-token and malformed tool-use responses
  map to explicit run outcomes without exposing the key.
- [Factory](backend/app/llm/factory.py): under `LOCAL_ONLY`, an Anthropic or OpenAI configuration
  is refused before any SDK client is constructed.
- [OpenAI adapter](backend/app/llm/providers/openai.py) (**user-approved addition
  beyond the two-adapter handoff spec**): official SDK (`openai==3.61.0`), Responses
  API function calling with `store=False`. It uses `AI_PROVIDER=openai` and `OPENAI_API_KEY`
  and requires `--allow-cloud`. The base URL is fixed (`OPENAI_BASE_URL` is ignored)
  and retries are bounded. Refusal, incomplete output, rate limit, timeout and authentication
  errors map to explicit outcomes. Built-in OpenAI tools are never requested;
  reasoning items are not exposed.
- Run deadline (**user-approved spec change**): the default stays 180 s. For local
  providers (Ollama, vLLM) only, `run --deadline-seconds N` (up to 900) extends both the run deadline
  and the request timeout. Cloud providers above 180 s are refused.
  `run --output-limit N` (default 2048, max 8192) sets the output tokens per model call;
  for reasoning models this includes hidden thinking.

Local Ollama on this machine: v0.40.19 is installed without sudo in `~/.local/ollama`, and models
are stored in `~/.ollama`. Start it with
`OLLAMA_HOST=127.0.0.1:11434 ~/.local/ollama/bin/ollama serve`. Model `qwen3:4b` is
pulled and passes `provider-health`, but neither `qwen3:4b`, `qwen2.5:3b`, nor `qwen2.5:7b` completed a
valid edit here (see
[VERIFICATION.md](VERIFICATION.md)).

Local vLLM on this machine: the server listens on port 6006 and serves `qwen3.8-27b`
with `--tool-call-parser qwen3_coder --enable-auto-tool-choice`. Use
`AI_PROVIDER=vllm AI_MODEL=qwen3.8-27b VLLM_BASE_URL=http://127.0.0.1:6006`. It passes
`provider-health`, and live edits succeed (see [VERIFICATION.md](VERIFICATION.md)).

### Testing the AI and its tool calls

`eval` runs the scenario prompts in [fixtures/agent-evals.json](fixtures/agent-evals.json)
through the real orchestrator and tool registry with the configured model. It then checks
the run status, which tools were called, and the room and catalog-block counts in the
published drawing. It does not assess the model's text. It prints each step of a failing run:
model replies, tool calls with their arguments, rejected calls with the validation reason,
and orchestrator decisions such as tool nudges. It exits non-zero if any case fails.

```bash
uv run --offline --locked python -m app.cli eval --provider vllm             # all cases
uv run --offline --locked python -m app.cli eval --provider vllm --only studio-stair --verbose
uv run --offline --locked python -m app.cli eval --provider vllm --report ../artifacts/eval.json
```

Model output varies between runs, so run the suite more than once before drawing a
conclusion. Add a case by appending to `cases` with `input`/`requirements` fixture paths
(relative to the scenario file), a `prompt`, and `expect` (`status`, `tools_called`, `rooms_min`,
`blocks_min`, `max_model_calls`). The same step trace is stored with every web run and shown
in the run card under "N model calls · M tool calls".

Residual dependency notes: the Anthropic SDK installs `opentelemetry-api`
(API only, no exporter). The SDK still honours `ANTHROPIC_CUSTOM_HEADERS` if
set in the server environment. The OpenAI SDK still reads `OPENAI_ORG_ID`,
`OPENAI_PROJECT_ID` and `OPENAI_LOG`; do not set `OPENAI_LOG` when prompts must
stay out of logs.

### OpenAI with direnv

Install [direnv](https://direnv.net/docs/installation.html), then from the
project root:

```sh
cp -n .envrc.example .envrc
chmod 600 .envrc
# Edit .envrc locally: uncomment OPENAI_API_KEY and replace the placeholder.
direnv allow .
```

`.envrc` is Git-ignored; never commit or share your key. The example selects
`gpt-4.1` alongside the local vLLM Qwen model; change `OPENAI_MODEL` if your
OpenAI account uses a different model.
After each edit to `.envrc`, run `direnv allow .` again. For automatic loading
when entering the directory, configure the
[direnv shell hook](https://direnv.net/docs/hook.html).

Start the backend with the approved environment (this also works without a
shell hook):

```sh
cd backend
direnv exec .. uv run --offline --locked uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Restart an existing backend after changing the key. Configuring OpenAI does not
authorize cloud inference: projects remain `LOCAL_ONLY` by default, and OpenAI
requests require explicit `CLOUD_ALLOWED` project authorization. Authorized
requests send the relevant prompts and drawing context to OpenAI.

## M3 local API

The API persists projects, user/assistant messages, run outcomes and immutable
revision snapshots in SQLite. Project creation requires a canonical drawing and
requirements payload and immediately validates and exports the initial revision.
The project-create request accepts `inference_policy` (default `LOCAL_ONLY`),
`drawing` and `requirements`; generation requires the current `base_revision_id`
and a configured `provider_id`. A run returns `202` and can be polled at
`GET /api/runs/{id}`. Use `GET /api/projects/{id}/history` and
`POST /api/projects/{id}/history/navigate` to navigate the saved drawing timeline.
Revision endpoints remain available for fetching snapshots, previews and
DXF/PDF, including snapshots from abandoned branches. API responses
never contain provider credentials or client-selected filesystem paths.

Start a single server process, bound to loopback:

```sh
cd backend
export AI_PROVIDER=ollama AI_MODEL=<installed-tool-capable-model>
export OLLAMA_BASE_URL=http://127.0.0.1:11434
uv run --offline --locked uvicorn app.main:app --host 127.0.0.1 --port 8000
```

By default, SQLite and artifacts are stored under
`~/.local/share/draftforge`; set `DRAFTFORGE_DATA_DIR` to use another local
directory. The API rejects non-loopback hosts and non-loopback browser origins.
It also verifies the connecting peer is loopback; a remote client cannot gain
access by spoofing a localhost `Host` header.
Cloud inference still requires a project explicitly created with
`CLOUD_ALLOWED`; listing providers does not make a cloud health request.
Generation runs in-process, so restarting the server marks unfinished runs
`interrupted` and preserves the last committed revision. The API never returns
provider credentials or client-selected filesystem paths. See
[VERIFICATION.md](VERIFICATION.md) for API test evidence.

## M4 local web workspace

The React/Vite workspace runs separately from FastAPI. Use Node.js 22.12 or
newer. Start the API in one terminal from the repository root:

```sh
cd backend
DRAFTFORGE_DATA_DIR=~/.local/share/draftforge \
  uv run --offline --locked uvicorn app.main:app --host 127.0.0.1 --port 8000
```

In another terminal:

```sh
cd frontend
npm ci
npm run dev
```

Open the loopback URL printed by Vite (normally `http://127.0.0.1:5173`). The
development server proxies `/api` to `127.0.0.1:8000`; neither server should be
bound to a network interface. With no `AI_PROVIDER` configured, the UI can
create a project from local JSON, view its generated SVG, and download saved
DXF/PDF files, but generation is unavailable. Configure a supported server-side
provider to enable AI changes. The UI lists only configured providers; cloud
inference remains unavailable unless the project is explicitly created with
cloud authorization. Cloud requests send prompt and drawing data to that
provider.

The workspace uses Radix Themes with light and dark modes (default: follow the
system; the topbar menu overrides it and stores the choice in the browser).
With the Ask AI tool in the plan's tool rail active, clicking a room, wall,
door, window or fixture on the active revision adds it as a chip to the chat
composer. The IDs are sent as `references`; the API validates them and appends
a factual description of each entity to the prompt the provider receives.

New plans start as a **Blank plan** (a four-wall shell sized in metres, with
presets), from a natural-language brief, or from imported JSON. Brief
clarifications and the validated SVG candidate remain in a separate draft until
the user accepts it; acceptance creates the starting drawing.

The tool rail groups the canvas tools, each with a single-key shortcut:
Move (V), Edit (E), Ask AI (A); Wall (W), Room (R), Door (D), Window (N);
Box (B), Round (O), Library (L); Measure (M), Note (T) and Exact (typed
coordinates). Walls are drawn with two clicks (axis-locked and snapped); Room
clicks inside an enclosed space and asks for a name; Door/Window click on a
wall to insert a 900/1200 mm opening; Box/Round drag a shape and name it as a
custom fixture; Library places approved catalog fixtures. Esc cancels, then
returns to Move. Move drags fixtures and slides openings along their host
walls; Edit exposes typed properties (including opening widths) and a
validated delete action. Selecting an item shows resize handles: drag them to
resize custom fixtures (boxes and rounds), rooms (their name label stays
centred), door/window widths, and wall or dimension ends (walls keep their
axis and hosted openings stay put). Sizes snap to 10 mm; hold Alt for free
sizing, or focus a handle and use the arrow keys (Shift for 100 mm). Catalog
fixtures keep their catalog size. In Edit mode with nothing selected, the sheet
shows footprint handles on its east and north edges (the origin stays at the
south-west corner); dragging stops at the outer wall faces.

**Rules** (above the canvas) opens the plan rules: footprint width/depth, an
optional exact seat count, required rooms, fixtures and doors (add or remove),
and optional geometry checks — fixtures may not overlap, stay clear of walls,
stay inside their room; rooms may not overlap; rooms stay clear of walls (off
by default, so partitions can be drawn inside a room). Wall axis/bounds,
opening fit and duplicate-id checks always apply. Saving validates the current
drawing against the new rules and adds an undoable step. The AI has the same
abilities: it edits the same rules with `update_plan_rules` when a request
implies it (and names every rule change in its reply), and otherwise asks a
question with answer buttons when a rule blocks the request.
Dimensions remain independent annotations with
editable endpoints and offset. Door/window height is not modeled in this 2D
plan. Every successful edit is validated and saved; this is not a freeform CAD
editor.

The file picker reads JSON in the browser and submits the parsed payload to the
local API; it never sends the selected filesystem path. Use **Undo** or **Redo**
to immediately activate a saved drawing. Every edit, Undo and Redo is logged as
a one-line event in the chat thread; consecutive events collapse into one row.
Ctrl/Cmd+Z undoes; Ctrl/Cmd+Shift+Z or Ctrl+Y redoes, without overriding native
editing shortcuts in text fields. A new edit after Undo clears Redo; earlier
snapshots and their exports remain stored. History survives restarts, and
exports follow the active drawing.

Frontend checks:

```sh
cd frontend
npm test
npm run build
npm run lint
```

## What is checked

- Strict Pydantic input types and limits mirror the [drawing and operation contracts](contracts/).
  Global entity IDs must be unique. Create/update/delete operations are applied
  to a working copy; full replacements must match the declared entity type.
- Shapely geometry checks use finished wall faces, rotated block footprints,
  room rectangles and directed hosting walls. Linear tolerance is 0.1 mm.
  Touching edges and intentional wall joins are allowed. Footprint dimensions,
  named rooms, required doors/fixtures and optional seat count are checked
  separately. The fixed-size synthetic catalog includes common home, office
  and restaurant furniture/fixtures, including a schematic straight-run stair
  symbol; it is not an unlimited object library. The stair's 1000 × 4400 mm
  footprint does not model floor-to-floor rise or verify code compliance.
- Wall outlines are split at openings. An `in` swing goes toward the left
  normal of the directed wall; `left` hinges at the start of the opening.
  Furniture/equipment are native block inserts, dimensions are measured from
  explicit points, and labels are editable text.
- Before publication the engine reloads and audits the DXF, checks its
  entities against the snapshot, renders both sheets from that DXF, and parses
  the finished SVG and PDF. A staging directory is renamed only after success.
  Failed runs do not overwrite a prior bundle.

## Limits and next gate

The scripted fixture is offline. Provider adapters are covered by mocked
contract tests; no cloud request was made. Live Ollama tests were attempted but
none of the tested local models completed a valid edit. Real models can signal
clarification as plain text, which the coordinator currently reports as
`unsupported` when no edit was made. Only local files and synthetic symbols
are used in the included demo. There is no arbitrary CAD import,
multi-user access or remote deployment.

PDF/SVG are fit-to-page (**NTS**); SVG needs a viewer supporting embedded CSS.
Geometry and sheet content are reproducible with the locked libraries and fonts;
DXF/PDF container timestamps and document identifiers can differ. Dimensions
are point-based, not associative. Update their endpoints explicitly when
revising a measured feature. Block bounds are not equipment specifications;
door swing clearance, traffic flow and regulatory compliance are not validated.
Actual opening, editing and plotting in the target AutoCAD version remain untested.

See the [verification record](VERIFICATION.md), [architecture](docs/02-architecture.md),
[provider requirements](docs/03-agent-and-providers.md) and [milestone plan](docs/06-implementation-plan.md).
The approved but not yet implemented sketch-to-CAD extension has its own
[implementation plan](docs/07-sketch-to-cad-plan.md). Next, complete the M4
local UI demo with a configured provider, then collect authorized
client-representative examples and run the benchmark/AutoCAD checks (M5).
