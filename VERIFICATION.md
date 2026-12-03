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

Live AI edits have succeeded only through the local vLLM adapter (see the evidence below).
Ollama's tested models did not produce a valid change. The scripted provider does not
interpret prompts and is not evidence of agent quality.

## M2 provider adapter evidence (mocked only)

[Provider tests](backend/tests/test_providers.py) run all four adapters
through the real coordinator. Native responses are served by in-process mock
transports (`httpx.MockTransport`, `httpx2.MockTransport`), so no network is used.

- Ollama: multiple tool calls in one turn, invalid geometry plus malformed
  argument JSON returned as tool errors with native `tool_name` ordering,
  correction to a published DXF/SVG/PDF bundle, stable unique call IDs,
  `done_reason=length`, non-loopback/proxied endpoints, cloud tags, remote or
  non-tool models (rejected before any `/api/chat` call), and outage → `failed`
  without fallback or publication (**T13, mocked**).
- vLLM: multiple tool calls with server-reused IDs remapped to unique internal IDs and
  paired with `tool_call_id` results, invalid geometry plus malformed argument JSON then
  correction to a published bundle, `enable_thinking=false` sent by default,
  `reasoning_content` not forwarded, `finish_reason=length`, unserved model or a failed
  tool-choice probe (rejected before inference), and non-loopback or path endpoints.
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

Live local evidence (vLLM, `qwen3.8-27b` = `sakamakismile/Qwen3.8-27B-MTP-NVFP4`, RTX 5090 32 GB,
`--tool-call-parser qwen3_coder --enable-auto-tool-choice`, server sampling temperature 0.6,
endpoint `http://127.0.0.1:6006`). Prompt: "Move the entrance 1 m left along the same wall.":
- `provider-health`: available; model listed and the tool-choice probe accepted (exit 0).
- First run: **succeeded**; 4 model calls, 3 tool calls, 0 corrections. The published
  `drawing.json` moves `door_entrance` on `wall_s` from `offset_mm` 5000 to 4000, together
  with the DXF/SVG/PDF exports.
- Thinking off (default), 2,048-token output limit, 8 runs: 6 **succeeded** (4–5 s each),
  1 **unsupported** (ended without proposing an edit), 1 **failed** with `model_call_budget`
  (12 calls). Nothing was published for the runs that did not succeed.
- Thinking off, `--output-limit 8192`, 4 runs: 4 **succeeded** (4–6 s).
- `VLLM_ENABLE_THINKING=1`, `--output-limit 8192`, 4 runs: 3 **succeeded** (8–26 s), 1
  **unsupported** (50 s).
- Results vary between runs because the server samples at temperature 0.6. This is a small
  sample for a single edit, not a benchmark.
- Plan drafts (brief "a small cafe with chairs and table", then "40 by 20"): at first every
  `submit_plan` was rejected, because `qwen3_coder` returns `$ref`-typed parameters as JSON
  strings, and the draft ended with `model_call_budget`. After these changes, 3 runs gave 2
  `review_required` (1 and 5 model calls) and 1 `unsupported` (the model emitted unparsed
  `<tool_call>` markup even after one nudge). The changes were: the adapter now decodes
  those strings, the prompt states the wall/room/seat conventions and the approved catalog,
  and drafts allow 12 calls / 300 s.
- Plan drafts now set `tool_required` (vLLM `tool_choice: "required"`, Anthropic `any`,
  OpenAI `required`; ignored by Ollama), because Qwen still sometimes answered in plain JSON
  text. In 9 live runs every draft ended in a real tool call: `review_required` or a
  clarification question, with no `missing_plan` or `model_call_budget` failures. In-app
  check: "Coffee shop, 12 m by 8 m…" produced a draft for review, accepted as revision 01;
  "Move the entrance door 2 m to the left" then **succeeded** as revision 02. Known gap: the
  door swing arc is not checked against blocks, and in that revision it overlaps a chair.
- Revision runs on the vLLM/Qwen server failed in three different ways:
  1. **Tool calls written as text.** Qwen wrote tool calls as plain text such as
     `{"tool": ...}` or `<tool_call>…`. The run ended as `unsupported` and the text was
     discarded. Fix: up to 3 nudges for markup-like text, each followed by one request with
     `tool_required`.
  2. **Empty or broken `operations` argument.** Qwen sometimes emitted
     `<function=apply_operations></function>` with no parameter (confirmed from the
     generated tokens via logprobs). It also sometimes wrote the `operations` array as a
     string with miscounted closing brackets. Each failure stayed in the history, so Qwen
     repeated it until the 12-call budget ran out. Fixes:
     - argument-less failed turns are dropped from the history and resampled (at most 3);
     - the adapter repairs bracket balance, and domain validation still applies;
     - tool errors now show the expected `operations` shape.
  3. **Point arrays rejected.** Tool inputs are now validated in JSON mode, so point arrays
     are accepted as tuples ("position expects a tuple").
  
  Results:
  - Before the fixes, replays succeeded in 4 of 6 runs.
  - After the fixes, 8 of 8 replays succeeded: 4 different block/door moves and rotations on
    the "coffee shop" project, using 4–7 model calls.
  - In-app, "Move table t1 500 mm to the right" **succeeded** as revision 03.
  - "Add more tables" ends `unsupported` with Qwen's explanation, now shown to the user,
    because the locked `seat_count` must match exactly.
  - Guided decoding (named `tool_choice`) produced valid but repetitive operation arrays,
    so it was not adopted.

Not verified: no Claude or OpenAI model ID,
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

## Room planner and user/AI parity evidence (live vLLM)

Model: `qwen3.8-27b` on the local vLLM server (`VLLM_BASE_URL=http://127.0.0.1:6006`).
Every trial ran the real `RunCoordinator` against a copy of the "Coffee shop test"
revision (kitchen 11600 x 2600 mm, 16-seat rule), with each tool call traced.
Nothing was published by these trials. Qwen samples at temperature 0.6, so tool
sequences vary between runs.

- `POST /room-plan`, kitchen east 2000 mm: valid. It moves `k2` (the fridge whose
  overlap broke the earlier "add toilet room" run). South 2400 mm returns 422
  `invalid_room` and names the maximum depth (2150 mm).
- "add a toilet room in the kitchen", before the guards: 1 of 2 trials used
  `add_room` and succeeded. The other hand-built an overlapping room and exhausted
  the model-call budget. An earlier live API run duplicated the room.
- The same prompt after the duplicate-name guard, the `add_room` hint on failed
  hand-built rooms and the prompt tightening: 3 of 3 trials succeeded via
  `add_room`, each with exactly one toilet room. One also placed a toilet
  fixture inside it.
- "add two more tables" with `seat_count: 16`, before atomic rules: the rule
  change was rejected because the drawing still had 16 seats. Qwen asked with
  three answer options. A second trial lost its budget sending `operations` as a
  JSON string.
- After `update_plan_rules` accepted `operations` and the registry accepted
  JSON-string arrays: 3 of 3 trials succeeded with the summary
  "Plan rules changed: 24 seats, note."
- Browser: in the Room tool, clicking inside the kitchen opened the split popover.
  It showed "Fits. Moves 1 fixture (k2) to make room." and a ghost outline. A
  7900 mm depth showed the planner's maximum-depth error.

**Test result:** backend 120 passed; frontend 52 passed; `tsc -b` and oxlint clean.

## Agent eval harness and tool-call trace evidence (live vLLM)

`python -m app.cli eval --provider vllm` against `qwen3.8-27b` (vLLM, local) on the
7 synthetic cases in `fixtures/agent-evals.json`. Each line is one full-suite run.

| Pass | Changes before the run | Result | Model calls |
|---|---|---|---|
| 1 | Harness only | 3/7 | 42 |
| 3 | Catalog in `get_drawing_state`, efficiency/catalog-first prompt, leaked Qwen XML call recovery, "to fit, set position to [x, y]" hints | 7/7 | 27 |
| 4 | none (repeat) | 5/7 | — |
| 5 | Move hint subtracts wall bodies; `add_room` hint scoped to new rooms | 5/7 | 42 |
| 6 | Repair of array items left unclosed (`…"entity": {…}, {"action": …`); JSON error now names the position | 6/7 | 29 |
| 7 | none (repeat) | 6/7 | 31 |

- Pass 5 failures: Qwen resent the same `operations` text 8 times, with an operation that
  closed its `entity` but not itself. The old error ("check that every { and [ is
  closed") gave no location, and bracket balancing cannot fix a missing brace in the middle of the text. Captured
  text now repairs to the intended 4 operations (`test_vllm_repairs_miscounted_brackets_in_stringified_arguments`).
- Remaining failures (passes 6–7, one per run, different cases): `restaurant-add-room`
  hand-built office walls instead of calling `add_room`, and `studio-ambiguous` placed
  6+ fixtures and kept trading one validation error for another (a wall overlap, then a non-catalog
  `table_round`) until the 3-correction budget ran out. The hints were correct in both
  traces. This is model variance, not a tool fault.
- The web run card stores and shows the same step trace (`agent_runs.trace_json`,
  additive migration); `test_api` asserts the scripted run returns a rejected and then an
  accepted `apply_operations` step.

**Test result:** backend 132 passed.
