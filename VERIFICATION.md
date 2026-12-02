# M0–M3 verification

Tested on Linux with CPython 3.12.3, the [backend lockfile](backend/uv.lock)
and DejaVu Sans. In `backend`, `uv sync --offline --locked --python /usr/bin/python3.12`
created a fresh virtual environment from the populated dependency cache.
`uv run --offline --locked pytest -q`: **77 passed, 0 failed, 0 skipped**.
The run reported 552 dependency deprecation warnings (ezdxf/pyparsing and SWIG).

| Gate | Evidence |
|---|---|
| T01, T05 | Both Draft 2020-12 contracts checked; baseline accepted by schema, Pydantic and geometry rules; dimension mismatch rejected. |
| T02–T04 | All four supplied negative batches rejected by the expected geometry rules without changing the prior snapshot or publishing a bundle. |
| T06 | Entrance offset changed from 5,000 to 4,000 mm on the south wall. All other snapshot values preserved; actual DXF hinge, swing and wall gap checked. |
| T07 | Both persisted R2013 DXFs reloaded with zero audit errors or fixes, mm units and 21 model-space entities each. Native inserts: six tables, refrigerator, counter. Dimension measurements: 12,000 and 9,000 mm. |
| T08 | SVG parsed, single-page vector PDF reopened. Repeated CLI generation produced matching JSON, identical SVG bytes and identical rasterized PDF pages to the corresponding saved samples. |
| M3 | API integration tests pass for project creation, fake-provider revisions, stale/active-run conflicts, restore, artifacts, restart recovery, cloud policy and loopback protections. |

[CAD tests](backend/tests/test_engine.py) additionally cover rotated footprints,
reversed wall direction, wall joints, room and opening intersections, duplicate
IDs, final-state checking of multi-operation batches, export failure cleanup
and overwrite refusal. The end-to-end export test rejects outbound socket connections.

**Visual review:** inspected the baseline SVG rendered with librsvg and the
revised PDF rendered with MuPDF. The sheets show the wall gaps, swing arcs,
table/chair and equipment symbols, room labels, dimensions and unclipped
preliminary/NTS notice. The entrance swing is close to the south row of chairs;
no clearance assessment was made. MuPDF's SVG reader did not reproduce the
embedded CSS strokes correctly; use a CSS-capable SVG viewer or the PDF.

Reproduction commands and sample links are in the [README](README.md).
These results do not establish AutoCAD compatibility, design approval,
regulatory compliance or live provider behavior. T13–T18 are not claimed.

## M2 scripted workflow evidence

The `run-scripted` CLI completed the exact sample scenario with result
`succeeded`, `model_calls=3`, `tool_calls=2`, `correction_rounds=1`.
Its first proposed entrance position was rejected (`opening_length`); the
second retained the stable door ID and moved its offset to 4,000 mm. The user
snapshot remained unchanged. The resulting [DXF](samples/scripted-entrance/drawing.dxf),
[SVG](samples/scripted-entrance/preview.svg) and
[PDF](samples/scripted-entrance/drawing.pdf) were created. The scripted flow is
also tested end-to-end from the fixture through SVG/PDF generation and DXF
reload/audit.

[Provider contract](backend/app/llm/base.py), [fixture provider](backend/app/llm/providers/fake.py),
[bounded coordinator](backend/app/agent/orchestrator.py) and [tool registry](backend/app/tools/registry.py)
are implemented. [Workflow tests](backend/tests/test_agent.py) additionally
verify malformed tool input, hallucinated tool names, geometry correction
exhaustion, clarification, deadlines, provider failure without fallback, and
cloud-profile denial under `LOCAL_ONLY`. These verify the scripted portions of
T09–T12. An explicit cloud-policy unit test uses only an in-process fake; it
does not make a cloud request.

**No live AI edit has succeeded.** Ollama was exercised locally, but its tested
models did not produce a valid change. The scripted provider does not interpret
prompts and is not evidence of agent quality.

## M2 provider adapter evidence (mocked only)

[Provider tests](backend/tests/test_providers.py) (30 cases) run all three adapters
through the real coordinator. Native responses are served by in-process mock
transports (`httpx.MockTransport`, `httpx2.MockTransport`), so no network is used.

- Ollama: multiple tool calls in one turn, invalid geometry plus malformed
  argument JSON returned as tool errors with native `tool_name` ordering,
  correction to a published DXF/SVG/PDF bundle, stable unique call IDs,
  `done_reason=length`, non-loopback/proxied endpoints, cloud tags, remote or
  non-tool models (rejected before any `/api/chat` call), and outage → `failed`
  without fallback or publication (**T13, mocked**).
- Anthropic (SDK 2.15.0): multiple `tool_use` blocks with an unknown tool and a
  validation error returned as `tool_result` errors, then successful
  correction. Requests stay on `api.anthropic.com` even with `ANTHROPIC_BASE_URL`
  set. Refusal, max tokens, HTTP 429, HTTP 401, timeout and empty tool use
  publish nothing and never echo the key.
- Factory: `LOCAL_ONLY` refuses Anthropic and OpenAI before the SDK client is
  constructed (**T12**). Missing model or unknown provider is rejected.
- OpenAI (SDK 3.61.0, user-approved third adapter): multiple `function_call`
  items including malformed argument JSON, `function_call_output` errors, then
  successful correction. Requests stay on `api.openai.com/v1/responses` even with
  `OPENAI_BASE_URL` set; `store=false` is sent. Refusal, `max_output_tokens`,
  HTTP 429, HTTP 401 and timeout publish nothing and never echo the key.

CLI smoke tests on this machine: `provider-health` and `run` reported
`Ollama is unavailable: ConnectError` (exit 1, no output directory). Anthropic
under `LOCAL_ONLY` and a non-loopback `OLLAMA_BASE_URL` were refused.

Live local evidence (Ollama v0.40.19, `qwen3:4b`, CPU only: 22 cores, 31 GB RAM, no GPU):
- `provider-health`: available, with tool support confirmed (exit 0). The server listens on 127.0.0.1 only.
- `run` "Move the entrance door 1 m left along the same wall.", with the default 180 s
  deadline: **failed**, `Ollama request timed out`; 0 completed model calls; nothing published.
- Same prompt with `--deadline-seconds 900`: **failed** after 10 min 49 s with status `failed`,
  issue `output_limit`; 2 model calls, 1 tool call (`get_drawing_state`), 0 corrections;
  nothing published. The model's hidden thinking used up the 2,048-token output budget
  before it emitted the edit call.
- Same prompt with `--deadline-seconds 900 --output-limit 8192`: **unsupported** after 8 min 13 s;
  2 model calls, 1 tool call (`get_drawing_state`), 0 corrections. The second call ended without
  proposing an edit. Nothing was published. The final text is not recorded, so the reason
  (for example a plain-text clarification) is unknown.
- `qwen2.5:3b` (no hidden thinking), same prompt, `--deadline-seconds 900`: **unsupported** in
  39 s. A diagnostic rerun (throwaway wrapper, not committed) showed the model calling
  `apply_operations` straight away with invented IDs (`main_entry_wall`) and fields that are not in the schema,
  without reading the drawing first. The registry rejected the call. The model then replied in text
  that it would retry, but ended its turn. Nothing was published. This is a model-quality limit,
  not an adapter fault.
- `qwen2.5:7b`, same prompt, `--deadline-seconds 900 --output-limit 8192`: **unsupported** after
  5 min 39 s. It made 2 tool calls but proposed no valid edit. A diagnostic rerun completed in
  about 4 min 40 s: its first call tried an incomplete `door` update (only `id` and `offset_mm`),
  its second invented door coordinates, and then it emitted a text-only response with fabricated
  entity fields. The registry/validation path rejected the operation; nothing was published.
  `/api/show` confirmed tool capability, so this is not evidence that the adapter can execute
  arbitrary tool requests correctly.
- Measured on single requests: prompt processing ~43 s for the 2,049-token initial prompt;
  generation ~8–17 tok/s; one call produced 1,284 thinking tokens (~150 s). Turning thinking off
  (`think:false`) puts the reasoning into the visible content on this model, so it is not used.

Not verified: no successful live edit, no Claude or OpenAI model ID,
API key or cloud authorization was available. Live wire compatibility, tool-use
quality and benchmarks (latency, success, corrections, usage) remain untested.
Parity between providers is not claimed.

## M3 API and persistence evidence

The localhost-only API and SQLAlchemy SQLite repository are implemented in
[main.py](backend/app/main.py), [routes.py](backend/app/api/routes.py) and
[repository.py](backend/app/persistence/repository.py). Projects begin with a
validated request-provided drawing/requirements snapshot. Generation is persisted
before an in-process task starts; project-level active-run locking and base
revision comparisons prevent conflicting or stale writes. Successful runs add
an immutable snapshot only after the artifact bundle exists. Failed runs leave
the active revision unchanged. Startup marks queued/running runs interrupted
and reconciles orphan artifact directories.

API integration tests cover initial revision export, scripted-provider
generation, revision listing, preview and DXF export, restore, failed-run
non-publication, stale-base and active-run conflicts, startup recovery,
explicit cloud policy, secret omission and loopback Host/Origin checks. No
live-provider API run is claimed. Start with one worker bound to 127.0.0.1;
multiple worker processes are not supported by this prototype.

Uvicorn smoke check: launched `app.main:app` on `127.0.0.1:8000`; `GET
/api/projects` returned 200. Integration middleware tests reject an external
Host, external Origin and non-loopback peer.

**Final test result:** 77 passed, 0 failed, 0 skipped; 552 dependency warnings.
