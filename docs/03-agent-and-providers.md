# 03 — Agent and inference providers

## Provider contract
Use a Python Protocol and dependency injection. Agent holds no references to SDKs.

```python
class LLMProvider(Protocol):
    @property
    def capabilities(self) -> ModelCapabilities: ...
    async def generate(self, request: LLMRequest) -> LLMResponse: ...
    async def health_check(self) -> HealthStatus: ...
```

Define Pydantic types: Message(role, ordered content blocks), TextBlock, ToolCall(id, name, arguments), ToolResult(call_id, payload, is_error), optional ImageBlock (reserved, not used by V0.1), ToolDefinition(name, description, input_schema), LLMRequest(messages, system_prompt, tools, output_limit), LLMResponse(ordered content, finish_reason, usage, opaque continuation metadata), ModelCapabilities(tool_calling, structured_output, vision, context_window optional), ProviderConfig(provider, model, approved_endpoint, timeouts, deployment_class). Usage fields may be unknown, not zero. Preserve ordered assistant blocks and provider-required continuation metadata within a run; adapters own native serialization. Do not expose reasoning traces. Ollama adapter maps tool calls to stable internal IDs and preserves native ordering/name requirements for results. Test multiple tool calls and tool errors with both providers. Capabilities are per model/configuration, not guaranteed by provider name.

## Implement two adapters only
- Anthropic: official SDK, Messages API and tool use. Configure an authorized available Claude model (prefer a capable Opus-class model for benchmark); verify model ID and SDK version from official docs. Handle refusal, max tokens, malformed output, rate limit, timeouts. API key server-side only.
- Ollama: configured local HTTP endpoint and installed, tool-capable model; use native chat/tool API. Validate tool arguments locally even if model emits malformed JSON. No cloud-hosted model tags or remote proxy in local-only mode. Model choice based on available hardware and same benchmark, not brand preference.

Use fixture-backed FakeProvider for CI, with realistic tool-call sequences and failure cases. Neither live API credentials nor GPU required for CI. A fake provider is not evidence of live model quality.

## Execution state machine
1. Lock project/run; record base revision and provider/model. Check policy and provider capability. Copy active drawing (or start empty); preserve requirements independently.
2. Ask model to extract/clarify necessary requirements and propose tool calls. Persist explicit constraints separately. The model has the same rule-editing ability as the user (ADR-11): it changes rules when the request implies it, otherwise asks via request_clarification with 2-4 answer options; it must not silently relax a rule to pass its own edit, and every rule change is named in the run summary. Essential missing dimensions => NEEDS_CLARIFICATION; unsupported request => UNSUPPORTED. Ask one concise question when necessary.
3. Validate each allowlisted call using Pydantic; dispatch serially; apply mutations transactionally to working copy. Return structured success/error and relevant entity IDs. Untrusted output never becomes executable code.
4. Allow model to inspect state and geometry; collect operations. Agent's statement that it is done is not acceptance. Backend always validates final state against locked requirements and revision invariants.
5. If invalid, return machine-readable errors and allow up to 3 correction rounds. Initial defaults: max 12 model calls, max 30 tool calls, max 100 operations per batch, 180 s run deadline, configurable bounded output/context. Enforce server-side; count retries against limits. Rate-limit retries are bounded, not endless.
   Implementation note: every run records a bounded step trace (at most 120 steps, each detail clipped to 400 characters): model replies with finish reason and token usage, tool calls with arguments or the rejection reason, and orchestrator notes such as tool nudges. The trace is stored with the run and returned by `GET /api/runs/{id}`. Validation errors for fixtures that do not fit include a concrete "to fit, set position to [x, y]" hint computed from the room minus wall bodies. The vLLM adapter recovers Qwen tool calls leaked as `<function=…><parameter=…>` text only for allowlisted tools with all required parameters present; otherwise the model is nudged. `python -m app.cli eval` replays the scenario prompts in `fixtures/agent-evals.json` against the configured provider and checks the outcomes.
6. Render real DXF, SVG and PDF from validated state; audit DXF and verify outputs exist and parse. If export fails, fail without committing. On success persist new immutable revision and artifacts; return summary, assumptions, warnings and export refs. If exhausted, timeout, canceled or provider fails, discard working copy, retain previous revision and return clear status.

## Tools (ten for V0.1, see ADR-11)
| Name | Input / output |
|---|---|
| get_drawing_state | No args or entity IDs; canonical snapshot/selected entities + locked constraints |
| initialize_drawing | width_mm, height_mm; creates empty rectangular boundary only if no drawing exists. Not registered in V0.1: blank plans are created by the project-create flow |
| update_plan_rules | full plan rules (footprint, seat target, required rooms/fixtures/doors, optional geometry checks, note); optional `operations` applied atomically with the rules (e.g. a higher seat count plus the tables it needs; the user's edit endpoint likewise accepts a batch and rules together); resizes the boundary to the footprint and fails if the result breaks the new rules. Same rules the user edits in the Rules dialog; used when the request implies a rule change, never silently to make the model's own edit pass |
| apply_operations | validated operations batch (see contract); atomic working-copy update, result IDs |
| get_available_blocks | optional category; vetted fixed-size symbols with IDs and dimensions |
| measure_geometry | entity ID or two points; deterministic distance, length or bounds. A room ID returns area, bounds, bounding walls by side, openings, fixture footprints, seats and free floor area |
| validate_drawing | current working copy, or an optional operations batch dry-run against it (never applied, no correction round consumed); structured errors/warnings with measured extents and overshoot |
| render_preview | current working copy; local preview reference and numeric summary; no external upload in V0.1 |
| add_room | host room, name, side, clear depth; the shared deterministic room planner (also behind the user's Add room dialog) adds a partition, door and label, shrinks the host and moves displaced fixtures to the nearest clear spot. Rejects a name that an existing room already uses, so retries cannot duplicate a room. Returns proposed operations and issues when it cannot apply. A failed hand-built room batch in `apply_operations`/`validate_drawing` carries an `info` hint pointing to it |
| find_free_position | fixture ID and optional room; nearest clear position/quarter turn inside the room |
| request_clarification | question and up to 4 answer options; ends the run as NEEDS_CLARIFICATION without changes. The UI shows the options as buttons and the answer starts a new run |

Export and persistence are backend-controlled, not model-controlled. Tool result shape: {ok, data, issues:[{code,severity,entity_ids,message}]}. Model only proposes actions, never reads arbitrary files or accesses OS/network. Tool calls referencing unknown entities, out-of-range numbers, unsupported operations or unauthorized actions fail safely.

## Security policy
Project policy = LOCAL_ONLY or CLOUD_ALLOWED; default LOCAL_ONLY. Policy checked per run before inference, not only UI. Provider configuration is trusted server-side, not arbitrary URLs from requests. Local-only must reject Anthropic and any nonverified local endpoint/model. Restrict local model network egress; no cloud fallback even on failure. In cloud mode, transmit only necessary prompt, relevant drawing state and tool results; not entire repository, keys or unrelated files. Use synthetic/sanitized data until written authorization and review of retention, residency, access controls, vendor contract. Local hosting alone is not encryption or privacy assurance. API key never stored in browser or repo. Disable external telemetry in local-only deployments; document residual dependencies. Redact prompt/drawing data from operational logs unless explicitly authorized. Localhost bind, OS permissions and disk encryption; remote access/multi-user are out of scope.

## Configuration example
```
AI_PROVIDER=ollama
AI_MODEL=<installed-tool-capable-local-model>
OLLAMA_BASE_URL=http://127.0.0.1:11434
# for authorized cloud mode only:
# AI_PROVIDER=anthropic
# AI_MODEL=<verified-Claude-model-id>
# ANTHROPIC_API_KEY=<secret>
# several providers selectable from the chat box:
# AI_PROVIDERS=vllm,openai
# VLLM_MODEL=<served-model-name>
# OPENAI_MODEL=<verified-OpenAI-model-id>
```
Project policy can be changed between runs with `POST /api/projects/{id}/inference-policy` (rejected while a run is active). The UI only sends it after the user presses an explicit consent button, and every change is recorded in the project conversation.
Provider switch allowed between runs; rebuild context from canonical state and user messages rather than replaying native tool transcripts from another vendor. Never switch during a run. Run the same benchmark per provider; report latency, success, invalid calls, corrections, usage/cost and local hardware. Do not claim parity until measured.
