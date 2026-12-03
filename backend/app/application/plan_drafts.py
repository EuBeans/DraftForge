import asyncio
import json
from math import isfinite
from pathlib import Path
from time import monotonic
from typing import Literal

from ezdxf.lldxf.const import DXFError
from pydantic import Field, ValidationError

from ..agent.orchestrator import InferencePolicy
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
    ToolDefinition,
    ToolResult,
)
from ..validation.validator import InvalidDrawing, Issue, validate

PLAN_SYSTEM_PROMPT = """Create a preliminary 2D building floor plan from the user's brief.
Do not assume the building is a restaurant. Support only the supplied canonical
geometry: rectangular boundary, axis-aligned walls, orthogonal named room outlines,
hosted doors/windows and approved catalog fixtures. Never claim code compliance.
Do not invent essential dimensions or uses. If an essential value is missing,
call request_clarification with one focused question. Otherwise submit a complete
candidate with submit_plan. Put noncritical defaults and uncertainties in
requirements.note. The backend validates geometry; the user must review the
candidate before it becomes a saved revision. Always respond by calling exactly one
of the two tools; never answer or ask questions in plain text.

Geometry conventions (millimetres, origin at the boundary's lower-left corner):
- Walls are centerlines; their full thickness must stay inside the boundary. Inset
  exterior wall centerlines by half the thickness, e.g. a 200 mm wall along the
  bottom of a 12000 x 9000 boundary runs from [100, 100] to [11900, 100].
- Room areas are clear and must not overlap any wall thickness or each other. A room
  may be rectangular or provide a simple, non-self-intersecting orthogonal
  outline as [x,y] vertices without repeating the first point; its min/max must match
  the outline bounds. Omit outline for a rectangle. An interior partition also has
  thickness: rooms on each side must stop half its thickness away from its centerline.
- room.line_style is continuous or dashed; room.hatch is none, solid or diagonal.
  wall.line_style is continuous or dashed. These styles affect drafting appearance,
  not geometry or code compliance. The automatic add_room planner accepts rectangular
  host rooms only.
- requirements.seat_count must equal the sum of seat counts of placed blocks.
  table_4 already includes its four chairs; never add separate chairs around it.
- Blocks are placed by footprint centre, must sit inside their room and must not
  overlap walls or other blocks. If submit_plan returns issues, each one reports
  measured extents and overshoot in mm; move or resize exactly the named entities
  by those amounts and resubmit the full plan. Copy, mirror and linear-array fixtures
  by creating new complete block/custom_fixture entities, each with a unique ID and
  destination room_id. Use only these approved block_id values:
{catalog}"""


def plan_system_prompt() -> str:
    lines = [
        f"  {s.id}: {s.width_mm:g} x {s.height_mm:g} mm, {s.seat_count} seats - {s.description}"
        for s in catalog().values()
    ]
    return PLAN_SYSTEM_PROMPT.format(catalog="\n".join(lines))


class PlanCandidate(Model):
    drawing: Drawing
    requirements: Requirements


class Clarification(Model):
    question: str = Field(min_length=1, max_length=1000)


class PlanDraftResult(Model):
    status: Literal["review_required", "needs_clarification", "unsupported", "failed"]
    summary: str
    question: str | None = None
    drawing: Drawing | None = None
    requirements: Requirements | None = None
    issues: list[Issue] = Field(default_factory=list)


class PlanDraftCoordinator:
    def __init__(
        self,
        provider: LLMProvider,
        *,
        policy: InferencePolicy,
        deadline_seconds: float = 300,
        max_model_calls: int = 12,
    ):
        self.provider = provider
        self.policy = policy
        self.deadline_seconds = deadline_seconds
        self.max_model_calls = max_model_calls
        if not isfinite(deadline_seconds) or deadline_seconds <= 0:
            raise ValueError("deadline must be finite and positive")

    @staticmethod
    def _tool(name: str, description: str, model: type[Model]) -> ToolDefinition:
        schema = model.model_json_schema()
        schema["additionalProperties"] = False
        return ToolDefinition(name=name, description=description, input_schema=schema)

    async def run(self, history: list[dict[str, str]], output_dir: Path) -> PlanDraftResult:
        if self.policy == InferencePolicy.LOCAL_ONLY and self.provider.deployment_class != "local":
            return PlanDraftResult(
                status="failed",
                summary="LOCAL_ONLY policy rejects non-local inference before provider call.",
                issues=[Issue(code="cloud_policy_denied", entity_ids=[], message="Cloud provider denied.")],
            )
        if not self.provider.capabilities.tool_calling:
            return PlanDraftResult(
                status="unsupported",
                summary="The configured model does not advertise tool calling.",
                issues=[Issue(code="unsupported_capability", entity_ids=[],
                              message="Tool calling is required to create a validated plan.")],
            )
        if output_dir.exists() or output_dir.is_symlink():
            return PlanDraftResult(
                status="failed",
                summary="Refusing to overwrite an existing plan candidate.",
                issues=[Issue(code="output_exists", entity_ids=[], message="Candidate path already exists.")],
            )

        messages = [
            Message(role=entry["role"], content=[TextBlock(text=entry["content"])])
            for entry in history
        ]
        tools = [
            self._tool(
                "request_clarification",
                "Ask one focused question when essential dimensions, room uses or constraints are missing.",
                Clarification,
            ),
            self._tool(
                "submit_plan",
                "Submit a complete canonical drawing and requirements candidate for validation.",
                PlanCandidate,
            ),
        ]
        deadline = monotonic() + self.deadline_seconds
        nudged = False
        for _ in range(self.max_model_calls):
            remaining = deadline - monotonic()
            if remaining <= 0:
                return PlanDraftResult(
                    status="failed", summary="Plan generation exceeded its time limit.",
                    issues=[Issue(code="run_timeout", entity_ids=[], message="Plan generation timed out.")],
                )
            try:
                response = await asyncio.wait_for(
                    self.provider.generate(LLMRequest(
                        messages=messages,
                        system_prompt=plan_system_prompt(),
                        tools=tools,
                        output_limit=8192,
                        tool_required=True,
                    )),
                    timeout=remaining,
                )
            except TimeoutError:
                return PlanDraftResult(
                    status="failed", summary="The provider exceeded the plan-generation time limit.",
                    issues=[Issue(code="provider_timeout", entity_ids=[], message="Provider timed out.")],
                )
            except ProviderError as exc:
                return PlanDraftResult(
                    status="failed", summary="The provider failed; no alternate provider was selected.",
                    issues=[Issue(code="provider_error", entity_ids=[], message=str(exc))],
                )

            text = " ".join(block.text for block in response.content if isinstance(block, TextBlock)).strip()
            if response.finish_reason == "needs_clarification":
                return PlanDraftResult(
                    status="needs_clarification",
                    summary=text or "More information is needed before a plan can be created.",
                    question=text or None,
                )
            if response.finish_reason in ("refusal", "unsupported"):
                return PlanDraftResult(
                    status="unsupported",
                    summary=text or "The requested plan is not supported.",
                    issues=[Issue(code="unsupported_request", entity_ids=[], message=text or "Unsupported request.")],
                )
            if response.finish_reason == "max_tokens":
                return PlanDraftResult(
                    status="failed", summary="The plan response reached the model output limit.",
                    issues=[Issue(code="output_limit", entity_ids=[], message="Model output limit reached.")],
                )

            calls = [block for block in response.content if isinstance(block, ToolCall)]
            messages.append(Message(role="assistant", content=response.content))
            if not calls and not nudged:
                # Local models sometimes answer in prose or leak unparsed tool-call markup.
                nudged = True
                messages.append(Message(role="user", content=[TextBlock(
                    text="Respond only by calling submit_plan or request_clarification.")]))
                continue
            if not calls:
                return PlanDraftResult(
                    status="unsupported",
                    summary=text or "The model did not submit a plan or ask a clarification question.",
                    issues=[Issue(code="missing_plan", entity_ids=[],
                                  message="Expected submit_plan or request_clarification.")],
                )

            results: list[ToolResult] = []
            for call in calls:
                if call.arguments_error is not None:
                    results.append(self._tool_error(call, "input", call.arguments_error))
                    continue
                if call.name == "request_clarification":
                    try:
                        question = Clarification.model_validate(call.arguments).question
                    except ValidationError as exc:
                        results.append(self._tool_error(call, "input", str(exc)))
                        continue
                    return PlanDraftResult(
                        status="needs_clarification", summary=question, question=question,
                    )
                if call.name != "submit_plan":
                    results.append(self._tool_error(call, "unknown_tool", f"Tool is not allowlisted: {call.name}"))
                    continue
                try:
                    plan = PlanCandidate.model_validate_json(json.dumps(call.arguments))
                    validate(plan.drawing, plan.requirements, catalog())
                    publish_bundle(plan.drawing, plan.requirements, catalog(), output_dir)
                    return PlanDraftResult(
                        status="review_required",
                        summary="The candidate passed implemented geometry checks. Review its assumptions and dimensions before accepting.",
                        drawing=plan.drawing,
                        requirements=plan.requirements,
                    )
                except InvalidDrawing as exc:
                    issue_list = [issue.model_dump(mode="json") for issue in exc.issues]
                    results.append(ToolResult(
                        call_id=call.id, is_error=True,
                        payload={"ok": False, "error_category": "validation", "issues": issue_list},
                    ))
                except (ValidationError, ValueError, OSError, DXFError) as exc:
                    results.append(self._tool_error(call, "input", str(exc)))
            if results:
                messages.append(Message(role="tool", content=results))

        return PlanDraftResult(
            status="failed", summary="Plan generation reached its model-call limit.",
            issues=[Issue(code="model_call_budget", entity_ids=[], message="Model-call budget exhausted.")],
        )

    @staticmethod
    def _tool_error(call: ToolCall, category: str, message: str) -> ToolResult:
        issue = Issue(code=category, entity_ids=[], message=message)
        return ToolResult(
            call_id=call.id,
            is_error=True,
            payload={"ok": False, "error_category": category,
                     "issues": [issue.model_dump(mode="json")]},
        )
