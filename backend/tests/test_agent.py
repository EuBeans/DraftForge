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
        "measure_geometry", "validate_drawing", "render_preview", "add_room",
        "find_free_position", "update_plan_rules", "request_clarification",
    ]


def test_eval_case_checks_scripted_run_and_records_trace():
    from app.evals import EvalCase, format_report, load_suite, run_case

    assert load_suite(FIXTURES / "agent-evals.json").cases
    case = EvalCase.model_validate_json(json.dumps({
        "id": "move-door", "input": "restaurant-basic.json", "requirements": "requirements.json",
        "prompt": "Move the entrance 1 m left along the same wall.",
        "expect": {"tools_called": ["apply_operations"], "rooms_min": 2, "blocks_min": {"desk": 1}},
    }))
    report = asyncio.run(run_case(case, ScriptedProvider.from_fixture(SCRIPT), {}))

    assert report.run.status == RunStatus.SUCCEEDED
    assert report.failures == ["0 × desk (expected ≥ 1)"]
    tools = [(step.name, step.ok) for step in report.run.trace if step.kind == "tool"]
    assert tools == [("apply_operations", False), ("apply_operations", True)]
    rejected = next(step for step in report.run.trace if not step.ok)
    assert rejected.detail.startswith("✗ validation:") and "door_entrance" in rejected.detail
    assert "FAIL" in format_report(report, verbose=False)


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
    assert "11700..12700 mm along wall_s, which is 11800 mm long; it is 900 mm too far" in (
        result.issues[0].message)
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
    assert len(tools.definitions) <= 9
    measured = tools.dispatch(ToolCall(
        name="measure_geometry", id="measure", arguments={"entity_id": "wall_s"}
    ))
    assert measured.payload["data"] == {"kind": "length", "value_mm": 11800}
    preview = tools.dispatch(ToolCall(name="render_preview", id="preview", arguments={}))
    assert preview.payload["data"]["rendered"] is True
    assert not list(tmp_path.iterdir())


def test_ai_tools_manage_custom_fixtures_and_dimensions():
    tools = ToolRegistry(*models())
    fixture = {
        "id": "custom_counter", "name": "Custom counter", "category": "equipment",
        "width_mm": 1000, "depth_mm": 600, "position": [7000, 7500],
        "rotation_deg": 0, "room_id": "room_kitchen",
    }
    dimension = {
        "id": "dim_counter", "start": [6500, 8000], "end": [7500, 8000], "offset_mm": 500,
    }

    def apply(*operations):
        outcome = tools.dispatch(ToolCall(
            id="edit", name="apply_operations", arguments={"operations": list(operations)},
        ))
        assert outcome.payload["ok"], outcome.payload
        return outcome.payload["data"]

    apply(
        {"action": "create", "entity_type": "custom_fixture", "entity": fixture},
        {"action": "create", "entity_type": "dimension", "entity": dimension},
    )
    measured = tools.dispatch(ToolCall(
        id="measure-custom", name="measure_geometry", arguments={"entity_id": "custom_counter"},
    )).payload["data"]
    assert measured == {
        "kind": "custom_fixture", "name": "Custom counter", "shape": "rectangle", "width_mm": 1000,
        "depth_mm": 600, "bounds_mm": [6500, 7200, 7500, 7800],
    }
    room = tools.dispatch(ToolCall(
        id="measure-room", name="measure_geometry", arguments={"entity_id": "room_kitchen"},
    )).payload["data"]
    assert {item["id"] for item in room["fixtures"]} == {"fridge_1", "counter_1", "custom_counter"}
    assert next(item for item in room["fixtures"] if item["id"] == "custom_counter")["seat_count"] == 0

    moved = fixture | {"width_mm": 1800, "position": [7500, 7500]}
    resized_dimension = dimension | {"end": [7800, 8000], "offset_mm": 300}
    apply(
        {"action": "update", "entity_type": "custom_fixture", "entity": moved},
        {"action": "update", "entity_type": "dimension", "entity": resized_dimension},
    )
    measured_dimension = tools.dispatch(ToolCall(
        id="measure-dimension", name="measure_geometry", arguments={"entity_id": "dim_counter"},
    )).payload["data"]
    assert measured_dimension == {"kind": "length", "value_mm": 1300}

    failed = tools.dispatch(ToolCall(id="overlap", name="apply_operations", arguments={
        "operations": [{"action": "create", "entity_type": "custom_fixture",
                        "entity": fixture | {"id": "custom_overlap", "position": [1000, 8200]}}],
    }))
    assert failed.is_error and failed.payload["issues"][0]["code"] == "custom_fixture_overlap"
    assert len(tools.drawing.custom_fixtures) == 1

    apply(
        {"action": "delete", "entity_type": "custom_fixture", "id": "custom_counter"},
        {"action": "delete", "entity_type": "dimension", "id": "dim_counter"},
    )
    assert not tools.drawing.custom_fixtures and not tools.drawing.dimensions[2:]


def test_ai_run_can_create_custom_fixture_and_dimension_with_audited_exports(tmp_path):
    fixture = {
        "id": "custom_counter", "name": "Custom counter", "category": "equipment",
        "width_mm": 1800, "depth_mm": 650, "position": [7000, 7500],
        "rotation_deg": 90, "room_id": "room_kitchen",
    }
    dimension = {
        "id": "dim_counter", "start": [6200, 7500], "end": [8000, 7500], "offset_mm": 500,
    }
    provider = ScriptedProvider([
        response(call("apply_operations", {"operations": [
            {"action": "create", "entity_type": "custom_fixture", "entity": fixture},
            {"action": "create", "entity_type": "dimension", "entity": dimension},
        ]})),
        response({"type": "text", "text": "Added the custom counter and its dimension."}, finish="stop"),
    ])
    drawing, requirements = models()
    result = asyncio.run(RunCoordinator(provider).run(
        "Add and dimension a custom counter.", drawing, requirements, tmp_path / "custom-run",
    ))

    assert result.status == RunStatus.SUCCEEDED
    assert result.tool_calls == 1
    assert "custom_fixture" in provider.requests[0].system_prompt
    assert "independent annotations" in provider.requests[0].system_prompt
    snapshot = json.loads((tmp_path / "custom-run" / "drawing.json").read_bytes())
    assert snapshot["custom_fixtures"] == [fixture | {"shape": "rectangle"}]
    assert any(dim["id"] == "dim_counter" for dim in snapshot["dimensions"])
    assert (tmp_path / "custom-run" / "drawing.dxf").is_file()
    assert (tmp_path / "custom-run" / "preview.svg").is_file()
    assert (tmp_path / "custom-run" / "drawing.pdf").is_file()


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


def test_update_plan_rules_resizes_footprint_and_rejects_rules_the_drawing_breaks():
    tools = ToolRegistry(*models())
    rules = tools.requirements.model_dump(mode="json")
    grown = tools.dispatch(ToolCall(id="t1", name="update_plan_rules", arguments={
        **rules, "width_mm": 13000, "seat_count": None, "required_room_names": ["DINING"]}))
    assert grown.payload["ok"] is True
    assert tools.drawing.boundary.width_mm == 13000 and tools.requirements.seat_count is None

    shrunk = tools.dispatch(ToolCall(id="t2", name="update_plan_rules", arguments={
        **rules, "width_mm": 11000}))
    assert shrunk.is_error and {i["code"] for i in shrunk.payload["issues"]} >= {"wall_bounds"}
    assert tools.drawing.boundary.width_mm == 13000


def test_apply_operations_without_operations_explains_expected_shape():
    tools = ToolRegistry(*models())
    for arguments in ({}, {"operations": '[{"action": "update"'}):
        outcome = tools.dispatch(ToolCall(id="empty", name="apply_operations", arguments=arguments))
        assert outcome.is_error and '"operations": [{"action"' in outcome.payload["issues"][0]["message"]


def test_measuring_a_room_summarises_its_walls_openings_and_fixtures():
    tools = ToolRegistry(*models())
    data = tools.dispatch(ToolCall(id="room", name="measure_geometry",
                                   arguments={"entity_id": "room_kitchen"})).payload["data"]
    assert data["value_mm2"] == 11600 * 3200
    assert {w["id"]: w["side"] for w in data["walls"]} == {
        "wall_e": "east", "wall_n": "north", "wall_w": "west", "wall_partition": "south"}
    assert [o["id"] for o in data["openings"]] == ["door_kitchen"]
    assert {f["id"] for f in data["fixtures"]} == {"fridge_1", "counter_1"}
    assert data["free_area_mm2"] == data["value_mm2"] - data["fixture_area_mm2"] > 0


def dry_run_outside_room(call_id="probe"):
    return call("validate_drawing", {"operations": [{
        "action": "update", "entity_type": "block",
        "entity": {"id": "table_1", "block_id": "table_4", "position": [800, 1800],
                   "rotation_deg": 0, "room_id": "room_dining"},
    }]}, call_id)


def test_validate_dry_run_reports_measured_issues_without_spending_corrections(tmp_path):
    drawing, requirements = models()
    provider = ScriptedProvider([
        response(dry_run_outside_room()),
        response(good_move()),
        response({"type": "text", "text": "Done."}, finish="stop"),
    ])
    result = asyncio.run(RunCoordinator(provider).run("edit", drawing, requirements, tmp_path / "out"))
    assert result.status == RunStatus.SUCCEEDED and result.correction_rounds == 0
    probe = provider.requests[1].messages[-1].content[0]
    assert not probe.is_error and probe.payload["data"] == {"valid": False, "dry_run": True}
    messages = {i["code"]: i["message"] for i in probe.payload["issues"]}
    assert "300 mm past the west edge x=200 of room room_dining" in messages["block_room"]
    assert drawing.blocks[0].position == (2000, 1800)


def test_apply_operations_reports_only_the_declared_entity_type_errors():
    tools = ToolRegistry(*models())
    outcome = tools.dispatch(ToolCall(id="bad", name="apply_operations", arguments={
        "operations": [{"action": "update", "entity_type": "block", "entity": {
            "id": "table_1", "block_id": "table_4", "position": [2000, 1800], "rotation_deg": 45}}]}))
    message = outcome.payload["issues"][0]["message"]
    assert outcome.is_error and "invalid block entity: rotation_deg" in message
    assert "Wall" not in message and "Room" not in message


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


def test_add_room_splits_host_and_moves_displaced_fixtures():
    tools = ToolRegistry(*models())
    added = tools.dispatch(ToolCall(id="room", name="add_room", arguments={
        "host_room_id": "room_kitchen", "name": "TOILET", "side": "north", "size_mm": 1500}))
    assert added.payload["ok"] is True and added.payload["data"]["applied"] is True
    assert set(added.payload["data"]["moved_ids"]) == {"fridge_1", "counter_1"}
    rooms = {room.id: room for room in tools.drawing.rooms}
    assert rooms["room_toilet"].min == (200, 7300) and rooms["room_kitchen"].max == (11800, 7150)
    assert any(door.wall_id == "wall_toilet" for door in tools.drawing.doors)

    too_deep = tools.dispatch(ToolCall(id="deep", name="add_room", arguments={
        "host_room_id": "room_kitchen", "name": "STORE", "side": "south", "size_mm": 1500}))
    assert too_deep.is_error and "maximum" in too_deep.payload["issues"][0]["message"]

    twin = tools.dispatch(ToolCall(id="twin", name="add_room", arguments={
        "host_room_id": "room_kitchen", "name": "toilet", "side": "east", "size_mm": 1500}))
    assert twin.is_error and "already exists (room_toilet)" in twin.payload["issues"][0]["message"]


def test_rule_change_and_the_edits_it_needs_apply_together():
    drawing, requirements = models()
    tools = ToolRegistry(drawing, requirements)
    table = {"action": "create", "entity_type": "block", "entity": {
        "id": "table_extra", "block_id": "table_4", "position": [10600, 1800], "rotation_deg": 0,
        "room_id": "room_dining"}}
    alone = tools.dispatch(ToolCall(id="alone", name="apply_operations", arguments={"operations": [table]}))
    assert alone.is_error and alone.payload["issues"][0]["code"] == "seat_count"
    rules = {**requirements.model_dump(mode="json"), "seat_count": requirements.seat_count + 4}
    raised = tools.dispatch(ToolCall(id="rules", name="update_plan_rules",
                                     arguments={**rules, "operations": json.dumps([table])}))
    assert raised.payload["ok"] is True
    assert tools.requirements.seat_count == requirements.seat_count + 4
    assert any(block.id == "table_extra" for block in tools.drawing.blocks)


def test_hand_built_room_failures_point_to_add_room():
    tools = ToolRegistry(*models())
    room = {"action": "create", "entity_type": "room",
            "entity": {"id": "room_toilet", "name": "TOILET", "min": [200, 5600], "max": [2000, 8800]}}
    applied = tools.dispatch(ToolCall(id="hand", name="apply_operations", arguments={"operations": [room]}))
    assert applied.is_error
    assert applied.payload["issues"][-1]["code"] == "hint"
    assert "add_room" in applied.payload["issues"][-1]["message"]
    dry = tools.dispatch(ToolCall(id="dry", name="validate_drawing", arguments={"operations": [room]}))
    assert dry.payload["issues"][-1]["code"] == "hint"


def test_add_room_returns_proposal_and_issues_when_fixtures_cannot_fit():
    drawing, requirements = models()
    tools = ToolRegistry(drawing, requirements)
    result = tools.dispatch(ToolCall(id="room", name="add_room", arguments={
        "host_room_id": "room_dining", "name": "OFFICE", "side": "south", "size_mm": 4000}))
    data = result.payload["data"]
    assert result.payload["ok"] is True and data["applied"] is False
    assert data["unplaced_ids"] and data["proposed_operations"]
    assert {i["code"] for i in result.payload["issues"]} & {"block_room", "block_wall", "block_overlap"}
    assert tools.drawing == drawing


def test_request_clarification_returns_question_with_answer_options(tmp_path):
    drawing, requirements = models()
    provider = ScriptedProvider([response(call("request_clarification", {
        "question": "Seat count is fixed at 24. How should I add tables?",
        "options": ["Raise the seat count to 32", "Swap two 4-seat tables for 6-seat tables"]}))])
    result = asyncio.run(RunCoordinator(provider).run("add tables", drawing, requirements, tmp_path / "out"))
    assert result.status == RunStatus.NEEDS_CLARIFICATION
    assert result.summary.startswith("Seat count is fixed")
    assert [(i.code, i.message) for i in result.issues] == [
        ("answer_option", "Raise the seat count to 32"),
        ("answer_option", "Swap two 4-seat tables for 6-seat tables")]
    assert not list(tmp_path.iterdir())


def test_ai_rule_changes_are_named_in_the_run_summary(tmp_path):
    drawing, requirements = models()
    rules = {**requirements.model_dump(mode="json"), "seat_count": None}
    provider = ScriptedProvider([
        response(call("update_plan_rules", rules, "rules")),
        response({"type": "text", "text": "Removed the seat target."}, finish="stop"),
    ])
    result = asyncio.run(RunCoordinator(provider).run("drop the seat rule", drawing, requirements,
                                                       tmp_path / "out"))
    assert result.status == RunStatus.SUCCEEDED
    assert result.summary.startswith("Plan rules changed: no seat target.")
