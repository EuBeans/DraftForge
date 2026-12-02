import asyncio
import json

import pymupdf
import pytest

from app.agent.orchestrator import InferencePolicy, RunCoordinator, RunLimits, RunStatus
from app.config import FIXTURES
from app.domain.drawing import Drawing, Requirements
from app.llm.base import (
    HealthStatus,
    LLMRequest,
    LLMResponse,
    ModelCapabilities,
    ToolCall,
)
from app.llm.providers.fake import ScriptedProvider
from app.tools.registry import ToolRegistry

BASE = FIXTURES / "restaurant-basic.json"
REQ = FIXTURES / "requirements.json"
SCRIPT = FIXTURES / "fake-entrance-run.json"


def models():
    return (
        Drawing.model_validate_json(BASE.read_bytes()),
        Requirements.model_validate_json(REQ.read_bytes()),
    )


def test_scripted_workflow_repairs_then_exports_audited_drawing(tmp_path):
    drawing, requirements = models()
    before = drawing.model_dump(mode="json")
    provider = ScriptedProvider.from_fixture(SCRIPT)
    output = tmp_path / "run"
    result = asyncio.run(RunCoordinator(provider).run(
        "Move the entrance 1 m left along the same wall.", drawing, requirements, output
    ))

    assert result.status == RunStatus.SUCCEEDED
    assert result.provider_id == "scripted-offline"
    assert result.model_id == "fixture-v1"
    assert (result.model_calls, result.tool_calls, result.correction_rounds) == (3, 2, 1)
    assert drawing.model_dump(mode="json") == before
    snapshot = json.loads((output / "drawing.json").read_bytes())
    assert snapshot["doors"][0]["offset_mm"] == 4000
    assert (output / "drawing.dxf").is_file()
    assert (output / "preview.svg").is_file()
    with pymupdf.open(output / "drawing.pdf") as pdf:
        assert pdf.page_count == 1 and len(pdf[0].get_drawings()) > 20
    first_tool_result = provider.requests[1].messages[-1].content[0]
    assert first_tool_result.is_error is True
    assert first_tool_result.payload["issues"][0]["code"] == "opening_length"
    assert [tool.name for tool in provider.requests[0].tools] == [
        "get_drawing_state", "apply_operations", "get_available_blocks",
        "measure_geometry", "validate_drawing", "render_preview",
    ]


def test_local_only_rejects_cloud_before_provider_invocation(tmp_path):
    class CloudScript(ScriptedProvider):
        deployment_class = "cloud"

    drawing, requirements = models()
    provider = CloudScript.from_fixture(SCRIPT)
    result = asyncio.run(RunCoordinator(provider).run("edit", drawing, requirements, tmp_path / "blocked"))
    assert result.status == RunStatus.FAILED
    assert result.issues[0].code == "cloud_policy_denied"
    assert provider.calls == 0 and not provider.requests
    assert not list(tmp_path.iterdir())


def test_cloud_policy_requires_explicit_opt_in(tmp_path):
    class CloudScript(ScriptedProvider):
        deployment_class = "cloud"

    drawing, requirements = models()
    provider = CloudScript.from_fixture(SCRIPT)
    result = asyncio.run(RunCoordinator(
        provider, policy=InferencePolicy.CLOUD_ALLOWED
    ).run("edit", drawing, requirements, tmp_path / "authorized"))
    assert result.status == RunStatus.SUCCEEDED
    assert provider.calls == 3


def response(*blocks, finish="tool_calls"):
    return LLMResponse.model_validate({"content": list(blocks), "finish_reason": finish})


def call(name, arguments, call_id="test"):
    return {"type": "tool_call", "id": call_id, "name": name, "arguments": arguments}


def good_move(call_id="valid"):
    return call("apply_operations", {"operations": [{
        "action": "update", "entity_type": "door",
        "entity": {"id": "door_entrance", "wall_id": "wall_s", "offset_mm": 4000,
                   "width_mm": 1000, "swing": "left_in"},
    }]}, call_id)


def test_unknown_tool_and_malformed_arguments_are_structured_and_non_executable(tmp_path):
    drawing, requirements = models()
    provider = ScriptedProvider([
        response(call("read_filesystem", {"path": "/etc/passwd"}, "hallucinated")),
        response(call("apply_operations", {"operations": [{"action": "update"}]}, "malformed")),
        response(good_move()),
        response({"type": "text", "text": "Done."}, finish="stop"),
    ])
    result = asyncio.run(RunCoordinator(provider).run("edit", drawing, requirements, tmp_path / "safe"))
    assert result.status == RunStatus.SUCCEEDED
    assert result.model_calls == 4 and result.tool_calls == 3
    first_outcome = provider.requests[1].messages[-1].content[0]
    second_outcome = provider.requests[2].messages[-1].content[0]
    assert first_outcome.payload["issues"][0]["code"] == "unknown_tool"
    assert second_outcome.payload["issues"][0]["code"] == "input"


def test_correction_budget_discards_working_copy_and_artifacts(tmp_path):
    drawing, requirements = models()
    invalid_args = {"operations": [{
        "action": "update", "entity_type": "door",
        "entity": {"id": "door_entrance", "wall_id": "wall_s", "offset_mm": 11700,
                   "width_mm": 1000, "swing": "left_in"},
    }]}
    provider = ScriptedProvider([
        response(call("apply_operations", invalid_args, call_id=f"bad-{n}"))
        for n in range(4)
    ])
    output = tmp_path / "exhausted"
    result = asyncio.run(RunCoordinator(provider).run("edit", drawing, requirements, output))
    assert result.status == RunStatus.FAILED
    assert result.correction_rounds == 3
    assert result.issues[0].code == "opening_length"
    assert provider.calls == 4 and not output.exists()
    assert drawing.doors[0].offset_mm == 5000


def test_provider_failure_has_no_fallback_or_publication(tmp_path):
    drawing, requirements = models()
    provider = ScriptedProvider([])
    result = asyncio.run(RunCoordinator(provider).run("edit", drawing, requirements, tmp_path / "failed"))
    assert result.status == RunStatus.FAILED
    assert result.issues[0].code == "provider_error"
    assert provider.calls == 0 and not list(tmp_path.iterdir())


def test_existing_output_is_rejected_before_provider_call(tmp_path):
    drawing, requirements = models()
    output = tmp_path / "existing"
    output.mkdir()
    provider = ScriptedProvider.from_fixture(SCRIPT)
    result = asyncio.run(RunCoordinator(provider).run("edit", drawing, requirements, output))
    assert result.status == RunStatus.FAILED
    assert result.issues[0].code == "output_exists"
    assert provider.calls == 0


def test_provider_timeout_is_bounded(tmp_path):
    class HangingProvider:
        provider_id = "offline-hanging-test"
        model_id = "test"
        deployment_class = "local"
        capabilities = ModelCapabilities(tool_calling=True, structured_output=True)

        async def generate(self, request: LLMRequest) -> LLMResponse:
            await asyncio.Event().wait()

        async def health_check(self):
            return HealthStatus(available=True, message="test")

    drawing, requirements = models()
    result = asyncio.run(RunCoordinator(
        HangingProvider(), limits=RunLimits(deadline_seconds=0.01)
    ).run("edit", drawing, requirements, tmp_path / "timeout"))
    assert result.status == RunStatus.TIMED_OUT
    assert result.issues[0].code == "provider_timeout"
    assert not list(tmp_path.iterdir())


def test_offline_tool_registry_measures_and_renders_without_file_access(tmp_path):
    drawing, requirements = models()
    tools = ToolRegistry(drawing, requirements)
    assert len(tools.definitions) <= 7
    measured = tools.dispatch(ToolCall(
        name="measure_geometry", id="measure", arguments={"entity_id": "wall_s"}
    ))
    assert measured.payload["data"] == {"kind": "length", "value_mm": 11800}
    preview = tools.dispatch(ToolCall(name="render_preview", id="preview", arguments={}))
    assert preview.payload["data"]["rendered"] is True
    assert not list(tmp_path.iterdir())


def test_clarification_stops_before_export(tmp_path):
    drawing, requirements = models()
    provider = ScriptedProvider([
        response({"type": "text", "text": "What is the required building width?"},
                finish="needs_clarification")
    ])
    result = asyncio.run(RunCoordinator(provider).run("Design a restaurant", drawing,
                                                       requirements, tmp_path / "clarify"))
    assert result.status == RunStatus.NEEDS_CLARIFICATION
    assert result.summary == "What is the required building width?"
    assert not list(tmp_path.iterdir())


def test_leaked_tool_markup_is_retried_once_with_forced_tool_call(tmp_path):
    drawing, requirements = models()
    provider = ScriptedProvider([
        response({"type": "text", "text": '<tool_call> {"get_drawing_state": {}}'}, finish="stop"),
        response(good_move()),
        response({"type": "text", "text": "Done."}, finish="stop"),
    ])
    result = asyncio.run(RunCoordinator(provider).run("edit", drawing, requirements, tmp_path / "out"))
    assert result.status == RunStatus.SUCCEEDED
    assert [r.tool_required for r in provider.requests] == [False, True, False]


def test_explanation_without_change_is_reported_to_the_user(tmp_path):
    drawing, requirements = models()
    reason = "Adding seats conflicts with the locked seat_count."
    provider = ScriptedProvider([
        response({"type": "text", "text": '```json\n{"tool": "get_drawing_state"}\n```'}, finish="stop"),
        response(call("get_drawing_state", {}, "state")),
        response({"type": "text", "text": reason}, finish="stop"),
    ])
    result = asyncio.run(RunCoordinator(provider).run("add tables", drawing, requirements, tmp_path / "out"))
    assert result.status == RunStatus.UNSUPPORTED and result.model_calls == 3
    assert [r.tool_required for r in provider.requests] == [False, True, False]
    assert result.summary.endswith(reason)
    assert not list(tmp_path.iterdir())


def test_tool_arguments_accept_json_arrays_for_point_tuples():
    drawing, requirements = models()
    tools = ToolRegistry(drawing, requirements)
    moved = {"id": "table_1", "block_id": "table_4", "position": [2000, 1900],
             "rotation_deg": 0, "room_id": "room_dining"}
    outcome = tools.dispatch(ToolCall(id="move", name="apply_operations", arguments={
        "operations": [{"action": "update", "entity_type": "block", "entity": moved}]}))
    assert outcome.payload["ok"], outcome.payload
    assert next(b for b in tools.drawing.blocks if b.id == "table_1").position == (2000, 1900)


def test_apply_operations_without_operations_explains_expected_shape():
    tools = ToolRegistry(*models())
    for arguments in ({}, {"operations": '[{"action": "update"'}):
        outcome = tools.dispatch(ToolCall(id="empty", name="apply_operations", arguments=arguments))
        assert outcome.is_error and '"operations": [{"action"' in outcome.payload["issues"][0]["message"]


def test_argument_less_failed_calls_are_resampled_without_polluting_history(tmp_path):
    drawing, requirements = models()
    provider = ScriptedProvider([
        response(call("apply_operations", {}, "empty1")),
        response(call("apply_operations", {}, "empty2")),
        response(good_move()),
        response({"type": "text", "text": "Done."}, finish="stop"),
    ])
    result = asyncio.run(RunCoordinator(provider).run("edit", drawing, requirements, tmp_path / "out"))
    assert result.status == RunStatus.SUCCEEDED
    history = [b for m in provider.requests[-1].messages for b in m.content if isinstance(b, ToolCall)]
    assert all(b.arguments for b in history)
