import asyncio
from enum import StrEnum
from math import isfinite
from pathlib import Path
from time import monotonic

from ezdxf.lldxf.const import DXFError
from pydantic import Field, field_validator

from ..application.artifacts import publish_bundle
from ..cad.blocks import catalog
from ..domain.drawing import Drawing, Requirements
from ..domain.entities import Model
from ..llm.base import (
    LLMProvider,
    LLMRequest,
    Message,
    ProviderError,
    TextBlock,
    ToolCall,
    ToolResult,
)
from ..tools.registry import ToolRegistry
from ..validation.validator import InvalidDrawing, Issue, validate

SYSTEM_PROMPT = """You propose bounded edits to a preliminary 2D building floor plan.
Use only the supplied deterministic tools. Never invent measurements or claim
regulatory compliance. Correct validation errors using the plan rules.
Do not assume the plan is for a restaurant; honor the user's stated building use.
The backend, not your message, decides whether a drawing is valid.
Start with get_drawing_state. The requirements are the user's plan rules (footprint,
seat_count, required rooms, blocks and doors, optional checks). Change them with
update_plan_rules only when the user explicitly asks to change a rule or the footprint;
never relax a rule just to make your own edit pass. If a request conflicts with a rule
the user did not ask to change, for example adding seats when seat_count is fixed, do
not apply operations; reply in plain text naming the rule, which the user can change.
Otherwise reply in plain text only after apply_operations or update_plan_rules has
succeeded. Never reply that no change is needed: the user asked for one, so either
apply it or name the rule that blocks it.

Tool workflow: for edits inside a room, call measure_geometry with the room ID to get
its bounds, bounding walls, openings, fixture footprints and free area. Check block
sizes with get_available_blocks. For a one-off fixture, use a custom_fixture entity
with an explicit name, furniture/equipment category, width_mm, depth_mm, position, and
quarter-turn rotation; it does not need a catalog block_id. Set shape to "circle" for a
round fixture, with width_mm equal to depth_mm as its diameter (default "rectangle").
Dimensions are independent annotations: start/end points determine the displayed
measurement, and changing a wall or opening does not move its dimensions automatically.
If an edit affects a dimension, update its endpoints in the same batch or ask before
making a material assumption. Doors and windows have 2D opening width and wall offset;
their height is not represented in this floor-plan model.

When unsure of a position, call validate_drawing with the proposed operations as a dry
run before applying them. An update replaces the whole entity, so include every field.
apply_operations is atomic: if it fails, nothing changed, and each issue reports
measured extents and overshoot in mm. Shift the geometry by exactly those amounts,
then retry."""

TOOL_NUDGE = ("Your last reply contained no valid tool call. Call the provided tools "
              "using the native function-calling format, or explain in plain text why "
              "the change cannot be made.")


DEFAULT_DEADLINE_SECONDS = 180
MAX_TOOL_NUDGES = 3
MAX_EMPTY_CALL_RESAMPLES = 3
MAX_LOCAL_DEADLINE_SECONDS = 900


def _check_deadline(deadline: float) -> None:
    if monotonic() >= deadline:
        raise TimeoutError("Run deadline exceeded before publish")


class InferencePolicy(StrEnum):
    LOCAL_ONLY = "LOCAL_ONLY"
    CLOUD_ALLOWED = "CLOUD_ALLOWED"


class RunStatus(StrEnum):
    SUCCEEDED = "succeeded"
    UNSUPPORTED = "unsupported"
    NEEDS_CLARIFICATION = "needs_clarification"
    FAILED = "failed"
    TIMED_OUT = "timed_out"


class RunLimits(Model):
    max_model_calls: int = Field(default=12, ge=1, le=12)
    max_tool_calls: int = Field(default=30, ge=1, le=30)
    max_operations: int = Field(default=100, ge=1, le=100)
    max_corrections: int = Field(default=3, ge=0, le=3)
    # Above the 180 s spec default only for explicitly extended local CPU runs (see cli --deadline-seconds).
    deadline_seconds: float = Field(default=180, gt=0, le=MAX_LOCAL_DEADLINE_SECONDS)
    output_limit: int = Field(default=2048, ge=1, le=8192)

    @field_validator("deadline_seconds")
    @classmethod
    def finite_deadline(cls, value):
        if not isfinite(value):
            raise ValueError("deadline must be finite")
        return value


class RunResult(Model):
    status: RunStatus
    provider_id: str
    model_id: str
    model_calls: int
    tool_calls: int
    correction_rounds: int
    output_dir: str | None = None
    summary: str
    issues: list[Issue] = Field(default_factory=list)


class RunCoordinator:
    def __init__(self, provider: LLMProvider, *, policy: InferencePolicy = InferencePolicy.LOCAL_ONLY,
                 limits: RunLimits | None = None):
        self.provider = provider
        self.policy = policy
        self.limits = limits or RunLimits()

    async def run(self, prompt: str, drawing: Drawing, requirements: Requirements,
                  output_dir: Path) -> RunResult:
        model_calls = tool_calls = operation_count = corrections = 0
        symbols = catalog()

        def result(status, summary, issues=None, path=None):
            return RunResult(
                status=status,
                provider_id=self.provider.provider_id,
                model_id=self.provider.model_id,
                model_calls=model_calls,
                tool_calls=tool_calls,
                correction_rounds=corrections,
                output_dir=str(path) if path else None,
                summary=summary,
                issues=issues or [],
            )

        if self.policy == InferencePolicy.LOCAL_ONLY and self.provider.deployment_class != "local":
            issue = Issue(code="cloud_policy_denied", entity_ids=[],
                          message="LOCAL_ONLY policy rejects non-local inference before provider call")
            return result(RunStatus.FAILED, issue.message, [issue])
        if output_dir.exists() or output_dir.is_symlink():
            issue = Issue(code="output_exists", entity_ids=[],
                          message="Refusing to overwrite an existing output directory")
            return result(RunStatus.FAILED, issue.message, [issue])
        if not self.provider.capabilities.tool_calling:
            issue = Issue(code="unsupported_capability", entity_ids=[],
                          message="Configured model does not advertise tool calling")
            return result(RunStatus.UNSUPPORTED, issue.message, [issue])
        try:
            validate(drawing, requirements, symbols)
        except InvalidDrawing as exc:
            return result(RunStatus.FAILED, "Base drawing failed validation", exc.issues)

        tools = ToolRegistry(drawing, requirements)
        messages = [Message(role="user", content=[TextBlock(text=prompt)])]
        deadline = monotonic() + self.limits.deadline_seconds
        correction_pending = False
        nudges = 0
        empty_resamples = 0
        force_tool = False
        last_validation_issues: list[Issue] = []
        while model_calls < self.limits.max_model_calls:
            if correction_pending:
                if corrections >= self.limits.max_corrections:
                    return result(RunStatus.FAILED, "Geometry correction budget exhausted",
                                  last_validation_issues)
                corrections += 1
                correction_pending = False
            remaining = deadline - monotonic()
            if remaining <= 0:
                issue = Issue(code="run_timeout", entity_ids=[], message="Run deadline exceeded")
                return result(RunStatus.TIMED_OUT, issue.message, [issue])
            request = LLMRequest(
                messages=messages,
                system_prompt=SYSTEM_PROMPT,
                tools=tools.definitions,
                output_limit=self.limits.output_limit,
                tool_required=force_tool,
            )
            force_tool = False
            try:
                response = await asyncio.wait_for(self.provider.generate(request), timeout=remaining)
                model_calls += 1
            except TimeoutError:
                issue = Issue(code="provider_timeout", entity_ids=[], message="Provider exceeded the run deadline")
                return result(RunStatus.TIMED_OUT, issue.message, [issue])
            except ProviderError as exc:
                issue = Issue(code="provider_error", entity_ids=[], message=str(exc))
                return result(RunStatus.FAILED, "Provider failed; no alternate provider was selected", [issue])

            text = " ".join(
                block.text for block in response.content if isinstance(block, TextBlock)
            ).strip()
            if response.finish_reason == "needs_clarification":
                return result(RunStatus.NEEDS_CLARIFICATION,
                              text or "Essential drawing information is missing")
            if response.finish_reason in ("refusal", "unsupported"):
                return result(RunStatus.UNSUPPORTED, text or "Provider cannot fulfill the request")
            if response.finish_reason == "max_tokens":
                issue = Issue(code="output_limit", entity_ids=[], message="Provider response reached its output limit")
                return result(RunStatus.FAILED, issue.message, [issue])

            calls = [block for block in response.content if isinstance(block, ToolCall)]
            messages.append(Message(role="assistant", content=response.content))
            if not calls:
                if tools.drawing == drawing and tools.requirements == requirements:
                    leaked = "<tool_call>" in text or "<function" in text or text.startswith(("```", "{"))
                    if nudges == 0 or (leaked and nudges < MAX_TOOL_NUDGES):
                        # Local models sometimes emit tool calls as unparsed text; retry with a forced call.
                        # A prose explanation after the first retry ends the run as unsupported.
                        nudges += 1
                        force_tool = True
                        messages.append(Message(role="user", content=[TextBlock(text=TOOL_NUDGE)]))
                        continue
                    summary = "Provider completed without proposing a drawing change"
                    if text and not leaked:
                        summary = f"{summary}: {text}"
                    return result(RunStatus.UNSUPPORTED, summary)
                try:
                    validate(tools.drawing, tools.requirements, symbols)
                    publish_bundle(
                        tools.drawing, tools.requirements, symbols, output_dir,
                        before_publish=lambda: _check_deadline(deadline),
                    )
                except TimeoutError:
                    issue = Issue(code="run_timeout", entity_ids=[],
                                  message="Run deadline exceeded; staged artifacts were discarded")
                    return result(RunStatus.TIMED_OUT, issue.message, [issue])
                except InvalidDrawing as exc:
                    return result(RunStatus.FAILED, "Final drawing failed validation", exc.issues)
                except (OSError, ValueError, DXFError) as exc:
                    issue = Issue(code="export_failed", entity_ids=[], message=str(exc))
                    return result(RunStatus.FAILED, "Export failed; no revision was published", [issue])
                summary = "Validated drawing and actual DXF/SVG/PDF artifacts published."
                return result(RunStatus.SUCCEEDED, summary, path=output_dir)

            tool_results: list[ToolResult] = []
            for call in calls:
                if tool_calls >= self.limits.max_tool_calls:
                    issue = Issue(code="tool_budget", entity_ids=[], message="Tool-call budget exhausted")
                    return result(RunStatus.FAILED, issue.message, [issue])
                tool_calls += 1
                if call.name == "apply_operations":
                    raw_operations = call.arguments.get("operations")
                    if isinstance(raw_operations, list):
                        operation_count += len(raw_operations)
                        if operation_count > self.limits.max_operations:
                            issue = Issue(code="operation_budget", entity_ids=[],
                                          message="Operation budget exhausted")
                            return result(RunStatus.FAILED, issue.message, [issue])
                tool_result = tools.dispatch(call)
                tool_results.append(tool_result)
                if monotonic() >= deadline:
                    issue = Issue(code="run_timeout", entity_ids=[], message="Run deadline exceeded")
                    return result(RunStatus.TIMED_OUT, issue.message, [issue])
                if tool_result.is_error and tool_result.payload.get("error_category") == "validation":
                    correction_pending = True
                    last_validation_issues = [
                        Issue.model_validate(i)
                        for i in tool_result.payload.get("issues", [])
                    ]
            if (empty_resamples < MAX_EMPTY_CALL_RESAMPLES
                    and all(not c.arguments for c in calls) and all(r.is_error for r in tool_results)):
                # Argument-less failed calls left in history tend to be repeated verbatim by local
                # models; drop the turn so the next sample is drawn from the unchanged context.
                empty_resamples += 1
                messages.pop()
                continue
            messages.append(Message(role="tool", content=tool_results))

        issue = Issue(code="model_call_budget", entity_ids=[], message="Model-call budget exhausted")
        return result(RunStatus.FAILED, issue.message, [issue])
