import asyncio
import json
import sqlite3
import time
from pathlib import Path
from uuid import uuid4
from fastapi.testclient import TestClient

from app.config import FIXTURES
from app.llm.base import (
    HealthStatus,
    LLMRequest,
    LLMResponse,
    ModelCapabilities,
    ToolCall,
)
from app.llm.providers.fake import ScriptedProvider
from app.main import create_app
from app.persistence.repository import ProjectRow, RunRow

BASE = FIXTURES / "restaurant-basic.json"
REQ = FIXTURES / "requirements.json"
SCRIPT = FIXTURES / "fake-entrance-run.json"


def project_payload(name="Integration project"):
    return {
        "name": name,
        "drawing": json.loads(BASE.read_bytes()),
        "requirements": json.loads(REQ.read_bytes()),
    }


def local_client(app):
    return TestClient(
        app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000),
    )


def test_project_generation_revisions_restore_preview_and_export(tmp_path):
    def provider_factory(_provider_id, _policy):
        return ScriptedProvider.from_fixture(SCRIPT)

    app = create_app(tmp_path, provider_factory)
    with local_client(app) as client:
        created = client.post("/api/projects", json=project_payload())
        assert created.status_code == 201
        project = created.json()
        original_revision = project["active_revision_id"]
        assert client.get(f"/api/revisions/{original_revision}/preview").status_code == 200

        accepted = client.post(
            f"/api/projects/{project['id']}/generate",
            json={
                "prompt": "Move the entrance door 1 m left along the same wall.",
                "base_revision_id": original_revision,
                "provider_id": "ollama",
            },
        )
        assert accepted.status_code == 202
        run_id = accepted.json()["id"]
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            run = client.get(f"/api/runs/{run_id}").json()
            if run["status"] not in ("queued", "running"):
                break
            time.sleep(0.01)
        assert run["status"] == "succeeded"
        assert [(step["name"], step["ok"]) for step in run["trace"] if step["kind"] == "tool"] == [
            ("apply_operations", False), ("apply_operations", True)]
        new_revision = run["resulting_revision_id"]
        assert new_revision != original_revision
        assert client.get(f"/api/revisions/{new_revision}/preview").status_code == 200
        exported = client.get(f"/api/revisions/{new_revision}/export?format=dxf")
        assert exported.status_code == 200
        assert b"$ACADVER" in exported.content and b"AC1027" in exported.content
        pdf = client.get(f"/api/revisions/{new_revision}/export?format=pdf")
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
        current = client.get(f"/api/projects/{project['id']}").json()
        assert current["active_revision_id"] == new_revision
        assert len(client.get(f"/api/projects/{project['id']}/revisions").json()["revisions"]) == 2
        history = client.get(f"/api/projects/{project['id']}/history").json()
        assert history["current_id"] == new_revision
        assert [entry["id"] for entry in history["entries"]] == [original_revision, new_revision]
        assert history["entries"][1]["label"] == "AI: Move the entrance door 1 m left along the same wall."
        stored = app.state.repository.get_revision(new_revision)["drawing_json"]
        artifact = (
            Path(tmp_path) / "artifacts" / project["id"] / "revisions"
            / new_revision / "drawing.json"
        )
        assert json.loads(artifact.read_bytes()) == json.loads(stored)

        stale = client.post(
            f"/api/projects/{project['id']}/generate",
            json={
                "prompt": "Make another change.",
                "base_revision_id": original_revision,
                "provider_id": "ollama",
            },
        )
        assert stale.status_code == 409
        restored = client.post(
            f"/api/projects/{project['id']}/restore",
            json={"revision_id": original_revision, "base_revision_id": new_revision},
        )
        assert restored.status_code == 200
        assert restored.json()["active_revision_id"] == original_revision
        assert len(client.get(f"/api/projects/{project['id']}/history").json()["entries"]) == 2
        messages = client.get(f"/api/projects/{project['id']}").json()["messages"]
        assert messages[-1]["content"] == "Restored Revision 01 as the active revision."
        branched = client.post(
            f"/api/projects/{project['id']}/generate",
            json={
                "prompt": "Move the entrance door 1 m left along the same wall.",
                "base_revision_id": original_revision,
                "provider_id": "ollama",
            },
        )
        assert branched.status_code == 202
        branch_run = wait_for_run(client, branched.json()["id"])
        assert branch_run["status"] == "succeeded"
        branch = branch_run["resulting_revision_id"]
        history = client.get(f"/api/projects/{project['id']}/history").json()
        assert [entry["id"] for entry in history["entries"]] == [original_revision, branch]
        assert client.get(f"/api/revisions/{new_revision}/state").status_code == 200


def test_failed_generation_does_not_change_revision_or_publish_artifacts(tmp_path):
    def provider_factory(_provider_id, _policy):
        return ScriptedProvider([
            LLMResponse(content=[], finish_reason="stop"),
            LLMResponse(content=[], finish_reason="stop"),
        ])

    app = create_app(tmp_path, provider_factory)
    with local_client(app) as client:
        project = client.post("/api/projects", json=project_payload()).json()
        revision_id = project["active_revision_id"]
        accepted = client.post(
            f"/api/projects/{project['id']}/generate",
            json={
                "prompt": "Make a change.",
                "base_revision_id": revision_id,
                "provider_id": "ollama",
            },
        )
        run_id = accepted.json()["id"]
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            run = client.get(f"/api/runs/{run_id}").json()
            if run["status"] not in ("queued", "running"):
                break
            time.sleep(0.01)
        assert run["status"] == "unsupported"
        assert run["resulting_revision_id"] is None
        assert client.get(f"/api/projects/{project['id']}").json()["active_revision_id"] == revision_id
        assert len(client.get(f"/api/projects/{project['id']}/revisions").json()["revisions"]) == 1
        assert len(client.get(f"/api/projects/{project['id']}/history").json()["entries"]) == 1


def test_active_run_rejects_second_mutation(tmp_path):
    class HangingProvider:
        provider_id = "scripted-offline"
        model_id = "hanging"
        deployment_class = "local"
        capabilities = ModelCapabilities(tool_calling=True, structured_output=True)

        async def generate(self, _request: LLMRequest) -> LLMResponse:
            await asyncio.Event().wait()

        async def health_check(self):
            return HealthStatus(available=True, message="ready")

    app = create_app(tmp_path, lambda *_: HangingProvider())
    with local_client(app) as client:
        project = client.post("/api/projects", json=project_payload()).json()
        base_id = project["active_revision_id"]
        payload = {
            "prompt": "Make a change.",
            "base_revision_id": base_id,
            "provider_id": "ollama",
        }
        first = client.post(f"/api/projects/{project['id']}/generate", json=payload)
        second = client.post(f"/api/projects/{project['id']}/generate", json=payload)
        assert first.status_code == 202
        assert second.status_code == 409
        edit = client.post(f"/api/projects/{project['id']}/edits", json={
            "base_revision_id": base_id,
            "batch": {"operations": [{
                "action": "create", "entity_type": "block",
                "entity": {"id": "sink_new", "block_id": "sink", "position": [10000, 3000],
                           "rotation_deg": 0, "room_id": "room_dining"},
            }]},
        })
        assert edit.status_code == 409
        assert edit.json()["code"] == "run_active"
        navigation = client.post(f"/api/projects/{project['id']}/history/navigate", json={
            "entry_id": base_id, "base_revision_id": base_id,
        })
        assert navigation.status_code == 409
        assert navigation.json()["code"] == "run_active"
        assert client.get(f"/api/projects/{project['id']}").json()["active_revision_id"] == base_id


def test_local_only_rejects_cloud_and_provider_listing_hides_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "anthropic")
    monkeypatch.setenv("AI_MODEL", "configured-model")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "do-not-return-this")
    app = create_app(tmp_path)
    with local_client(app) as client:
        project = client.post("/api/projects", json=project_payload()).json()
        denied = client.post(
            f"/api/projects/{project['id']}/generate",
            json={
                "prompt": "Make a change.",
                "base_revision_id": project["active_revision_id"],
                "provider_id": "anthropic",
            },
        )
        assert denied.status_code == 403
        assert denied.json()["code"] == "policy_denied"
        listing = client.get("/api/providers")
        assert listing.status_code == 200
        assert "do-not-return-this" not in listing.text
        assert listing.json()["providers"][0]["health"]["available"] is None


def test_project_requires_valid_initial_drawing_and_accepts_explicit_cloud_policy(tmp_path):
    app = create_app(tmp_path)
    with local_client(app) as client:
        invalid = project_payload("Invalid")
        invalid["drawing"]["boundary"]["width_mm"] = -1
        response = client.post("/api/projects", json=invalid)
        assert response.status_code == 422
        assert response.json()["code"] == "invalid_request"

        authorized = project_payload("Authorized cloud project")
        authorized["inference_policy"] = "CLOUD_ALLOWED"
        response = client.post("/api/projects", json=authorized)
        assert response.status_code == 201
        assert response.json()["inference_policy"] == "CLOUD_ALLOWED"


def test_provider_listing_checks_local_health_without_inference(tmp_path, monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "ollama")
    monkeypatch.setenv("AI_MODEL", "test-local")
    app = create_app(
        tmp_path, lambda *_: ScriptedProvider.from_fixture(SCRIPT),
    )
    with local_client(app) as client:
        response = client.get("/api/providers")
        assert response.status_code == 200
        provider = response.json()["providers"][0]
        assert provider["provider_id"] == "ollama"
        assert provider["health"]["available"] is True
        assert provider["capabilities"]["tool_calling"] is True


def test_local_and_cloud_providers_are_listed_and_cloud_is_a_project_toggle(tmp_path, monkeypatch):
    monkeypatch.setenv("AI_PROVIDERS", "ollama,openai")
    monkeypatch.setenv("OLLAMA_MODEL", "test-local")
    monkeypatch.setenv("OPENAI_MODEL", "test-cloud")
    monkeypatch.setenv("OPENAI_API_KEY", "do-not-return-this")
    app = create_app(tmp_path, lambda *_: ScriptedProvider.from_fixture(SCRIPT))
    with local_client(app) as client:
        listing = client.get("/api/providers").json()["providers"]
        assert [(p["provider_id"], p["model_id"], p["deployment_class"]) for p in listing] == [
            ("ollama", "test-local", "local"), ("openai", "test-cloud", "cloud")]
        assert listing[0]["health"]["available"] is True and listing[1]["health"]["available"] is None

        project = client.post("/api/projects", json=project_payload()).json()
        url = f"/api/projects/{project['id']}/inference-policy"
        allowed = client.post(url, json={"inference_policy": "CLOUD_ALLOWED"})
        assert allowed.status_code == 200 and allowed.json()["inference_policy"] == "CLOUD_ALLOWED"
        assert "Cloud models allowed" in allowed.json()["messages"][-1]["content"]
        local = client.post(url, json={"inference_policy": "LOCAL_ONLY"}).json()
        assert local["inference_policy"] == "LOCAL_ONLY"
        assert local["messages"][-1]["content"].startswith("Switched to local only")
        assert client.post(url, json={"inference_policy": "ANYWHERE"}).status_code == 422


def test_loopback_host_and_origin_are_required(tmp_path):
    app = create_app(tmp_path)
    with local_client(app) as client:
        external_origin = client.get(
            "/api/projects", headers={"origin": "https://outside.example"},
        )
        external_host = client.get(
            "/api/projects", headers={"host": "outside.example"},
        )
        assert external_origin.status_code == 403
        assert external_host.status_code == 403
    remote_app = create_app(tmp_path / "remote-peer")
    with TestClient(
        remote_app, base_url="http://127.0.0.1", client=("198.51.100.10", 50000),
    ) as client:
        assert client.get("/api/projects").status_code == 403


def test_startup_marks_unfinished_runs_interrupted(tmp_path):
    app = create_app(tmp_path)
    with local_client(app) as client:
        project = client.post("/api/projects", json=project_payload()).json()
        run = app.state.repository.start_run(
            run_id="b23b585b-3b73-4954-a2d2-e7b4ab7f5073",
            project_id=project["id"],
            base_revision_id=project["active_revision_id"],
            provider_id="ollama",
            model_id="test",
            prompt="pending run",
        )
        app.state.repository.mark_run_running(run["id"])

    with app.state.database.sessions.begin() as session:
        row = session.get(RunRow, run["id"])
        row.status = "running"
        project_row = session.get(ProjectRow, project["id"])
        project_row.active_run_id = run["id"]

    restarted = create_app(tmp_path)
    with local_client(restarted) as client:
        recovered = client.get(f"/api/runs/{run['id']}").json()
        assert recovered["status"] == "interrupted"
        assert client.get(f"/api/projects/{project['id']}").json()["active_run_id"] is None


def wait_for_run(client, run_id, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = client.get(f"/api/runs/{run_id}").json()
        if run["status"] not in ("queued", "running"):
            return run
        time.sleep(0.01)
    raise AssertionError("run did not finish")


def test_selection_map_projects_entities_into_preview_viewbox(tmp_path):
    app = create_app(tmp_path, lambda *_: ScriptedProvider.from_fixture(SCRIPT))
    with local_client(app) as client:
        project = client.post("/api/projects", json=project_payload()).json()
        revision_id = project["active_revision_id"]
        response = client.get(f"/api/revisions/{revision_id}/selection-map")
        assert response.status_code == 200
        body = response.json()
        width, height = body["view_box"]
        preview = client.get(f"/api/revisions/{revision_id}/preview").text
        assert f'viewBox="0 0 {width:.0f} {height:.0f}"' in preview

        drawing = json.loads(BASE.read_bytes())
        expected = {e["id"] for key in (
            "walls", "rooms", "doors", "windows", "blocks", "custom_fixtures", "annotations", "dimensions",
        )
                    for e in drawing.get(key, [])}
        entities = {e["id"]: e for e in body["entities"]}
        assert set(entities) == expected
        for entity in entities.values():
            assert len(entity["outline"]) >= 3
            assert all(0 <= x <= width and 0 <= y <= height for x, y in entity["outline"])
        assert entities["label_dining"]["kind"] == "annotation"
        assert entities["dim_width"]["kind"] == "dimension"
        a, b, c, d, e, f = body["model_to_svg"]
        assert abs(a * d - b * c) > 0
        x, y = next(block["position"] for block in drawing["blocks"] if block["id"] == "table_1")
        center = [
            sum(point[axis] for point in entities["table_1"]["outline"]) / 4
            for axis in (0, 1)
        ]
        assert abs(center[0] - (a * x + c * y + e)) < 0.1
        assert abs(center[1] - (b * x + d * y + f)) < 0.1
        # The south wall sits below the north wall because SVG y grows downward.
        south_y = max(y for _, y in entities["wall_s"]["outline"])
        north_y = max(y for _, y in entities["wall_n"]["outline"])
        assert south_y > north_y
        assert f'M {entities["wall_n"]["outline"][0][0]:.0f} ' in preview

        missing = client.get("/api/revisions/00000000-0000-0000-0000-000000000000/selection-map")
        assert missing.status_code == 404


def test_catalog_placement_uses_existing_validation_and_revision_pipeline(tmp_path):
    app = create_app(tmp_path)
    with local_client(app) as client:
        catalog_response = client.get("/api/catalog/blocks")
        assert catalog_response.status_code == 200
        blocks = {block["id"]: block for block in catalog_response.json()["blocks"]}
        assert blocks["sink"]["width_mm"] == 600
        assert (blocks["stair_straight"]["width_mm"], blocks["stair_straight"]["height_mm"]) == (1000, 4400)
        assert "not a code-checked stair" in blocks["stair_straight"]["description"]
        assert blocks["column_square"]["width_mm"] == 300
        assert blocks["column_round"]["width_mm"] == 300

        project = client.post("/api/projects", json=project_payload()).json()
        base_id = project["active_revision_id"]
        entity = {
            "id": "fixture_new", "block_id": "sink",
            "position": [2000, 1800], "rotation_deg": 0, "room_id": "room_dining",
        }

        def place(block):
            return client.post(f"/api/projects/{project['id']}/edits", json={
                "base_revision_id": base_id,
                "batch": {"operations": [{
                    "action": "create", "entity_type": "block", "entity": block,
                }]},
            })

        overlapping = place(entity)
        assert overlapping.status_code == 422
        assert any(issue["code"] == "block_overlap" for issue in overlapping.json()["details"])
        assert client.get(f"/api/projects/{project['id']}").json()["active_revision_id"] == base_id

        extra_seat = place({**entity, "block_id": "chair", "position": [11000, 1000]})
        assert extra_seat.status_code == 422
        assert any(issue["code"] == "seat_count" for issue in extra_seat.json()["details"])

        placed = place({**entity, "position": [11000, 1000]})
        assert placed.status_code == 200, placed.json()
        new_id = placed.json()["active_revision_id"]
        assert new_id != base_id
        old_drawing = client.get(f"/api/revisions/{base_id}/state").json()["drawing"]
        new_drawing = client.get(f"/api/revisions/{new_id}/state").json()["drawing"]
        assert not any(block["id"] == "fixture_new" for block in old_drawing["blocks"])
        assert any(block["id"] == "fixture_new" for block in new_drawing["blocks"])
        assert client.get(f"/api/revisions/{new_id}/export?format=dxf").status_code == 200
        assert place({**entity, "id": "fixture_stale", "position": [10000, 1000]}).status_code == 409


def test_generation_references_are_described_to_provider_and_validated(tmp_path):
    providers = []

    def provider_factory(_provider_id, _policy):
        provider = ScriptedProvider.from_fixture(SCRIPT)
        providers.append(provider)
        return provider

    app = create_app(tmp_path, provider_factory)
    with local_client(app) as client:
        project = client.post("/api/projects", json=project_payload()).json()
        revision_id = project["active_revision_id"]
        rejected = client.post(f"/api/projects/{project['id']}/generate", json={
            "prompt": "Fix this.", "base_revision_id": revision_id,
            "provider_id": "ollama", "references": ["door_missing"],
        })
        assert rejected.status_code == 422
        assert rejected.json()["code"] == "unknown_reference"
        assert app.state.repository.get_project(project["id"])["active_revision_id"] == revision_id

        accepted = client.post(f"/api/projects/{project['id']}/generate", json={
            "prompt": "Move this door 1 m left.", "base_revision_id": revision_id,
            "provider_id": "ollama", "references": ["door_entrance", "wall_s"],
        })
        assert accepted.status_code == 202
        assert wait_for_run(client, accepted.json()["id"])["status"] == "succeeded"
        first = providers[-1].requests[0].messages[0].content[0].text
        assert first.startswith("Move this door 1 m left.\n\nReferenced drawing entities")
        assert "- door door_entrance: on wall wall_s, offset 5000 mm, width 1000 mm" in first
        assert "- wall wall_s: start (100, 100) mm" in first
        messages = client.get(f"/api/projects/{project['id']}").json()["messages"]
        assert any(m["content"] == first for m in messages)


def generic_plan():
    drawing = {
        "schema_version": "1.0", "units": "mm",
        "boundary": {"width_mm": 10000, "height_mm": 8000},
        "walls": [
            {"id": "wall_s", "start": [100, 100], "end": [9900, 100], "thickness_mm": 200},
            {"id": "wall_e", "start": [9900, 100], "end": [9900, 7900], "thickness_mm": 200},
            {"id": "wall_n", "start": [9900, 7900], "end": [100, 7900], "thickness_mm": 200},
            {"id": "wall_w", "start": [100, 7900], "end": [100, 100], "thickness_mm": 200},
        ],
        "rooms": [
            {"id": "room_living", "name": "LIVING", "min": [300, 300], "max": [6000, 3900]},
            {"id": "room_bedroom", "name": "BEDROOM", "min": [300, 4200], "max": [5000, 7600]},
            {"id": "room_bath", "name": "BATHROOM", "min": [6200, 4200], "max": [9600, 7600]},
        ],
        "doors": [
            {"id": "door_entry", "wall_id": "wall_s", "offset_mm": 4500,
             "width_mm": 900, "swing": "left_in"},
        ],
        "windows": [
            {"id": "window_n", "wall_id": "wall_n", "offset_mm": 2000, "width_mm": 1600},
        ],
        "blocks": [], "annotations": [], "dimensions": [],
    }
    requirements = {
        "width_mm": 10000, "height_mm": 8000,
        "required_room_names": ["LIVING", "BEDROOM", "BATHROOM"],
        "required_block_ids": [], "required_door_ids": [],
        "note": "Synthetic residential example; exact internal partitions need review.",
    }
    return drawing, requirements


def plan_tool_response(drawing, requirements):
    return LLMResponse.model_validate({
        "content": [{
            "type": "tool_call", "id": "submit-plan", "name": "submit_plan",
            "arguments": {"drawing": drawing, "requirements": requirements},
        }],
        "finish_reason": "tool_calls",
    })


def wait_for_plan_draft(client, draft_id, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        draft = client.get(f"/api/drafts/{draft_id}").json()
        if draft["status"] not in ("queued", "running"):
            return draft
        time.sleep(0.01)
    raise AssertionError("plan draft did not finish")


def test_conversational_plan_draft_clarifies_reviews_then_accepts_generic_floorplan(tmp_path):
    drawing, requirements = generic_plan()
    provider = ScriptedProvider([
        LLMResponse.model_validate({
            "content": [{
                "type": "tool_call", "id": "clarify-1", "name": "request_clarification",
                "arguments": {"question": "What is the approximate outside width and depth?"},
            }],
            "finish_reason": "tool_calls",
        }),
        plan_tool_response(drawing, requirements),
    ])
    app = create_app(tmp_path, lambda *_: provider)
    with local_client(app) as client:
        started = client.post("/api/drafts", json={
            "name": "Apartment layout", "brief": "Create a compact two-bedroom apartment.",
            "inference_policy": "LOCAL_ONLY", "provider_id": "ollama",
        })
        assert started.status_code == 202
        draft_id = started.json()["id"]
        clarified = wait_for_plan_draft(client, draft_id)
        assert clarified["status"] == "needs_clarification"
        assert clarified["summary"] == "What is the approximate outside width and depth?"
        assert client.get("/api/projects").json()["projects"] == []

        answered = client.post(f"/api/drafts/{draft_id}/answer", json={
            "answer": "10 m wide by 8 m deep.",
        })
        assert answered.status_code == 202
        candidate = wait_for_plan_draft(client, draft_id)
        assert candidate["status"] == "review_required", candidate["issues"]
        assert candidate["candidate"]["drawing"]["rooms"][1]["name"] == "BEDROOM"
        assert candidate["candidate"]["requirements"].get("seat_count") is None
        assert "internal partitions need review" in candidate["candidate"]["requirements"]["note"]
        assert client.get(f"/api/drafts/{draft_id}/preview").status_code == 200
        assert client.get("/api/projects").json()["projects"] == []
        assert len(provider.requests) == 2
        assert provider.requests[1].messages[-1].content[0].text == "10 m wide by 8 m deep."

        accepted = client.post(f"/api/drafts/{draft_id}/accept")
        assert accepted.status_code == 200, accepted.text
        project = accepted.json()
        assert project["name"] == "Apartment layout"
        assert project["active_revision_id"]
        assert client.get(f"/api/drafts/{draft_id}").json()["status"] == "accepted"
        saved = client.get(f"/api/revisions/{project['active_revision_id']}/state").json()
        assert saved["drawing"]["boundary"]["width_mm"] == 10000
        assert saved["requirements"].get("seat_count") is None
        assert client.get(f"/api/revisions/{project['active_revision_id']}/export?format=dxf").status_code == 200


def test_manual_edits_are_validated_and_committed_as_immutable_revisions(tmp_path):
    app = create_app(tmp_path, lambda *_: ScriptedProvider.from_fixture(SCRIPT))
    with local_client(app) as client:
        project = client.post("/api/projects", json=project_payload()).json()
        base_id = project["active_revision_id"]
        invalid = client.post(f"/api/projects/{project['id']}/edits", json={
            "base_revision_id": base_id,
            "batch": {"operations": [{
                "action": "update", "entity_type": "door",
                "entity": {"id": "door_entrance", "wall_id": "wall_s",
                           "offset_mm": 12000, "width_mm": 1000, "swing": "left_in"},
            }]},
        })
        assert invalid.status_code == 422
        assert invalid.json()["code"] == "drawing_invalid"
        assert client.get(f"/api/projects/{project['id']}").json()["active_revision_id"] == base_id
        assert len(client.get(f"/api/projects/{project['id']}/revisions").json()["revisions"]) == 1

        updated = client.post(f"/api/projects/{project['id']}/edits", json={
            "base_revision_id": base_id,
            "batch": {"operations": [{
                "action": "update", "entity_type": "door",
                "entity": {"id": "door_entrance", "wall_id": "wall_s",
                           "offset_mm": 4000, "width_mm": 1000, "swing": "left_in"},
            }]},
        })
        assert updated.status_code == 200
        next_revision = updated.json()["active_revision_id"]
        assert next_revision != base_id
        assert len(client.get(f"/api/projects/{project['id']}/revisions").json()["revisions"]) == 2
        assert client.get(f"/api/revisions/{next_revision}/state").json()["drawing"]["doors"][0]["offset_mm"] == 4000

        stale = client.post(f"/api/projects/{project['id']}/edits", json={
            "base_revision_id": base_id,
            "batch": {"operations": [{
                "action": "update", "entity_type": "door",
                "entity": {"id": "door_entrance", "wall_id": "wall_s",
                           "offset_mm": 4200, "width_mm": 1000, "swing": "left_in"},
            }]},
        })
        assert stale.status_code == 409
        assert client.get(f"/api/projects/{project['id']}").json()["active_revision_id"] == next_revision


def test_history_jumps_persists_redo_and_branches_without_deleting_snapshots(tmp_path):
    app = create_app(tmp_path)
    with local_client(app) as client:
        project = client.post("/api/projects", json=project_payload()).json()
        project_id = project["id"]
        base = project["active_revision_id"]
        history_url = f"/api/projects/{project_id}/history"

        def move_door(base_id, offset):
            response = client.post(f"/api/projects/{project_id}/edits", json={
                "base_revision_id": base_id,
                "batch": {"operations": [{
                    "action": "update", "entity_type": "door",
                    "entity": {"id": "door_entrance", "wall_id": "wall_s",
                               "offset_mm": offset, "width_mm": 1000, "swing": "left_in"},
                }]},
            })
            assert response.status_code == 200, response.json()
            return response.json()["active_revision_id"]

        initial = client.get(history_url).json()
        assert initial["current_id"] == base
        assert [entry["label"] for entry in initial["entries"]] == ["Starting plan"]
        first = move_door(base, 4000)
        second = move_door(first, 4200)
        history = client.get(history_url).json()
        assert [entry["id"] for entry in history["entries"]] == [base, first, second]
        assert history["entries"][1]["label"] == "Edited door: door entrance · offset 4000 mm"
        assert history["entries"][2]["label"] == "Edited door: door entrance · offset 4200 mm"

        jumped = client.post(f"{history_url}/navigate", json={
            "entry_id": base, "base_revision_id": second,
        })
        assert jumped.status_code == 200
        assert jumped.json()["active_revision_id"] == base
        messages = client.get(f"/api/projects/{project_id}").json()["messages"]
        assert messages[-1]["content"] == "Undid 2 changes"
        assert messages[-2]["content"] == "Edited door: door entrance · offset 4200 mm"
        assert client.get(f"/api/revisions/{base}/state").json()["drawing"]["doors"][0]["offset_mm"] == 5000

    restarted = create_app(tmp_path)
    with local_client(restarted) as client:
        history = client.get(history_url).json()
        assert history["current_id"] == base
        assert [entry["id"] for entry in history["entries"]] == [base, first, second]
        redo = client.post(f"{history_url}/navigate", json={
            "entry_id": first, "base_revision_id": base,
        })
        assert redo.status_code == 200
        assert client.get(f"/api/projects/{project_id}").json()["messages"][-1]["content"] == "Redid: Edited door: door entrance · offset 4000 mm"
        assert client.get(f"/api/revisions/{first}/export?format=pdf").status_code == 200

        branched = client.post(f"/api/projects/{project_id}/edits", json={
            "base_revision_id": first,
            "batch": {"operations": [{
                "action": "update", "entity_type": "door",
                "entity": {"id": "door_entrance", "wall_id": "wall_s",
                           "offset_mm": 4500, "width_mm": 1000, "swing": "left_in"},
            }]},
        })
        assert branched.status_code == 200, branched.json()
        branch = branched.json()["active_revision_id"]
        history = client.get(history_url).json()
        assert history["current_id"] == branch
        assert [entry["id"] for entry in history["entries"]] == [base, first, branch]
        assert client.get(f"/api/revisions/{second}/state").json()["drawing"]["doors"][0]["offset_mm"] == 4200
        assert client.get(f"/api/revisions/{second}/export?format=dxf").status_code == 200
        assert len(client.get(f"/api/projects/{project_id}/revisions").json()["revisions"]) == 4

        stale = client.post(f"{history_url}/navigate", json={
            "entry_id": base, "base_revision_id": first,
        })
        assert stale.status_code == 409
        assert stale.json()["code"] == "stale_revision"
        abandoned = client.post(f"{history_url}/navigate", json={
            "entry_id": second, "base_revision_id": branch,
        })
        assert abandoned.status_code == 409
        assert abandoned.json()["code"] == "history_changed"
        assert client.get(history_url).json()["current_id"] == branch

        restored = client.post(f"/api/projects/{project_id}/restore", json={
            "revision_id": second, "base_revision_id": branch,
        })
        assert restored.status_code == 200
        assert [entry["id"] for entry in client.get(history_url).json()["entries"]] == [
            base, first, second,
        ]
        assert client.get(f"/api/revisions/{branch}/state").status_code == 200


def test_history_migrates_existing_database_and_picks_latest_descendant(tmp_path):
    project_id, base, earlier, latest, latest_child = (str(uuid4()) for _ in range(5))
    with sqlite3.connect(tmp_path / "draftforge.sqlite3") as connection:
        connection.executescript("""
            CREATE TABLE projects (
                id VARCHAR(36) PRIMARY KEY, name VARCHAR(120) NOT NULL,
                inference_policy VARCHAR(20) NOT NULL, active_revision_id VARCHAR(36),
                active_run_id VARCHAR(36), created_at VARCHAR(40) NOT NULL
            );
            CREATE TABLE revisions (
                id VARCHAR(36) PRIMARY KEY, project_id VARCHAR(36) NOT NULL,
                parent_revision_id VARCHAR(36), drawing_json TEXT NOT NULL,
                requirements_json TEXT NOT NULL, created_at VARCHAR(40) NOT NULL
            );
        """)
        connection.execute(
            "INSERT INTO projects VALUES (?, ?, ?, ?, ?, ?)",
            (project_id, "Existing project", "LOCAL_ONLY", base, None, "2024-01-01"),
        )
        for revision_id, parent, created in [
            (base, None, "2024-01-01"),
            (earlier, base, "2024-01-02"),
            (latest, base, "2024-01-03"),
            (latest_child, latest, "2024-01-02T12:00:00"),
        ]:
            connection.execute(
                "INSERT INTO revisions VALUES (?, ?, ?, ?, ?, ?)",
                (revision_id, project_id, parent, BASE.read_text(), REQ.read_text(), created),
            )

    for attempt in range(2):
        app = create_app(tmp_path)
        with local_client(app) as client:
            history_url = f"/api/projects/{project_id}/history"
            history = client.get(history_url).json()
            assert [entry["id"] for entry in history["entries"]] == [base, latest, latest_child]
            assert [entry["label"] for entry in history["entries"]] == [
                "Starting plan", "Drawing edit", "Drawing edit",
            ]
            assert history["current_id"] == (base if attempt == 0 else latest_child)
            assert client.get(f"/api/revisions/{earlier}/state").status_code == 200
            if attempt == 0:
                response = client.post(f"{history_url}/navigate", json={
                    "entry_id": latest_child, "base_revision_id": base,
                })
                assert response.status_code == 200


def test_manual_edits_accept_point_arrays_and_reject_unknown_entities(tmp_path):
    app = create_app(tmp_path, lambda *_: ScriptedProvider.from_fixture(SCRIPT))
    with local_client(app) as client:
        project = client.post("/api/projects", json=project_payload()).json()
        base_id = project["active_revision_id"]
        state = client.get(f"/api/revisions/{base_id}/state").json()["drawing"]
        table = next(block for block in state["blocks"] if block["id"] == "table_1")
        moved = client.post(f"/api/projects/{project['id']}/edits", json={
            "base_revision_id": base_id,
            "batch": {"operations": [{
                "action": "update", "entity_type": "block",
                "entity": {**table, "position": [table["position"][0] + 100, table["position"][1]]},
            }]},
        })
        assert moved.status_code == 200, moved.json()

        missing = client.post(f"/api/projects/{project['id']}/edits", json={
            "base_revision_id": moved.json()["active_revision_id"],
            "batch": {"operations": [{
                "action": "update", "entity_type": "block",
                "entity": {**table, "id": "table_missing"},
            }]},
        })
        assert missing.status_code == 422
        assert missing.json()["code"] == "invalid_operation"


def test_history_labels_name_custom_fixtures():
    from app.application.projects import _history_label
    from app.domain.drawing import Drawing
    from app.domain.operations import Batch

    fixture = {"id": "custom_fixture_abc", "name": "Prep table", "category": "equipment",
               "width_mm": 1600, "depth_mm": 600, "position": [3000, 7000], "rotation_deg": 0}
    raw = json.loads((FIXTURES / "restaurant-basic.json").read_bytes())
    base = Drawing.model_validate_json(json.dumps(raw | {"custom_fixtures": [fixture]}))

    def label(operation):
        return _history_label(Batch.model_validate({"operations": [operation]}), base)

    assert label({"action": "create", "entity_type": "custom_fixture",
                  "entity": fixture}) == "Added fixture: Prep table"
    assert label({"action": "delete", "entity_type": "custom_fixture",
                  "id": "custom_fixture_abc"}) == "Removed fixture: Prep table"


def test_blank_shell_is_built_up_with_validated_canvas_edits(tmp_path):
    # Mirrors the workspace "Blank plan" shell (frontend canvasGeometry.shellDrawing).
    def wall(wall_id, start, end, thickness=200):
        return {"id": wall_id, "start": start, "end": end, "thickness_mm": thickness}

    shell = {
        "schema_version": "1.0", "units": "mm",
        "boundary": {"width_mm": 12000, "height_mm": 9000},
        "walls": [wall("wall_s", [100, 100], [11900, 100]), wall("wall_e", [11900, 100], [11900, 8900]),
                  wall("wall_n", [11900, 8900], [100, 8900]), wall("wall_w", [100, 8900], [100, 100])],
        "rooms": [], "doors": [], "windows": [], "blocks": [], "custom_fixtures": [], "annotations": [],
        "dimensions": [{"id": "dim_width", "start": [0, 0], "end": [12000, 0], "offset_mm": -600},
                       {"id": "dim_depth", "start": [0, 0], "end": [0, 9000], "offset_mm": 600}],
    }
    requirements = {"width_mm": 12000, "height_mm": 9000, "required_room_names": [],
                    "required_block_ids": [], "required_door_ids": [], "note": "Blank shell."}
    app = create_app(tmp_path)
    with local_client(app) as client:
        created = client.post("/api/projects", json={"name": "Blank", "drawing": shell, "requirements": requirements})
        assert created.status_code in (200, 201), created.json()
        project = created.json()
        revision = project["active_revision_id"]

        def edit(*operations):
            nonlocal revision
            response = client.post(f"/api/projects/{project['id']}/edits", json={
                "base_revision_id": revision, "batch": {"operations": list(operations)},
            })
            assert response.status_code == 200, response.json()
            revision = response.json()["active_revision_id"]

        edit({"action": "create", "entity_type": "wall", "entity": wall("wall_p", [6000, 100], [6000, 8900], 150)})
        edit({"action": "create", "entity_type": "room",
              "entity": {"id": "room_a", "name": "Dining", "min": [200, 200], "max": [5925, 8800]}},
             {"action": "create", "entity_type": "annotation",
              "entity": {"id": "label_a", "position": [3062.5, 4500], "text": "Dining"}})
        edit({"action": "create", "entity_type": "door",
              "entity": {"id": "door_a", "wall_id": "wall_s", "offset_mm": 2450, "width_mm": 900, "swing": "left_in"}})
        edit({"action": "create", "entity_type": "window",
              "entity": {"id": "window_a", "wall_id": "wall_n", "offset_mm": 2000, "width_mm": 1200}})
        edit({"action": "create", "entity_type": "dimension",
              "entity": {"id": "dim_a", "start": [200, 4500], "end": [5925, 4500], "offset_mm": 0}})

        labels = [entry["label"] for entry in client.get(f"/api/projects/{project['id']}/history").json()["entries"]]
        # Canvas resize handles: a room drags its label along; walls and dimensions are labelled by length.
        edit({"action": "update", "entity_type": "room",
              "entity": {"id": "room_a", "name": "Dining", "min": [200, 200], "max": [5200, 8800]}},
             {"action": "update", "entity_type": "annotation",
              "entity": {"id": "label_a", "position": [2700, 4500], "text": "Dining"}})
        edit({"action": "update", "entity_type": "window",
              "entity": {"id": "window_a", "wall_id": "wall_n", "offset_mm": 2000, "width_mm": 1500}})
        edit({"action": "update", "entity_type": "wall", "entity": wall("wall_p", [6000, 100], [6000, 6000], 150)})
        edit({"action": "update", "entity_type": "dimension",
              "entity": {"id": "dim_a", "start": [200, 4500], "end": [5200, 4500], "offset_mm": 0}})
        # Workspace-generated IDs are left out of labels.
        generated = "door_" + "ab12" * 8
        edit({"action": "create", "entity_type": "door",
              "entity": {"id": generated, "wall_id": "wall_s", "offset_mm": 6500, "width_mm": 900, "swing": "left_in"}})
        edit({"action": "update", "entity_type": "door",
              "entity": {"id": generated, "wall_id": "wall_s", "offset_mm": 6500, "width_mm": 1200, "swing": "left_in"}})

        labels = [entry["label"] for entry in client.get(f"/api/projects/{project['id']}/history").json()["entries"]]
        assert labels == ["Starting plan", "Added wall: 8800 mm", "Added room: Dining",
                          "Added door: 900 mm", "Added window: 1200 mm", "Added dimension: 5725 mm",
                          "Resized room: Dining · 5000 × 8600 mm", "Resized window: window a · width 1500 mm",
                          "Resized wall: 5900 mm", "Resized dimension: 5000 mm",
                          "Added door: 900 mm", "Resized door · width 1200 mm"]
        state = client.get(f"/api/revisions/{revision}/state").json()["drawing"]
        assert [room["name"] for room in state["rooms"]] == ["Dining"]
        assert len(state["walls"]) == 5


def test_plan_rules_are_edited_as_undoable_revisions(tmp_path):
    app = create_app(tmp_path, lambda *_: ScriptedProvider.from_fixture(SCRIPT))
    with local_client(app) as client:
        project = client.post("/api/projects", json=project_payload()).json()
        url = f"/api/projects/{project['id']}/edits"
        base_id = project["active_revision_id"]
        rules = client.get(f"/api/revisions/{base_id}/state").json()["requirements"]
        assert rules["checks"]["rooms_clear_of_walls"] is False

        wall = client.post(url, json={"base_revision_id": base_id, "batch": {"operations": [{
            "action": "create", "entity_type": "wall",
            "entity": {"id": "wall_bar", "start": [6000, 200], "end": [6000, 3000], "thickness_mm": 100},
        }]}})
        assert wall.status_code == 200
        base_id = wall.json()["active_revision_id"]

        shrunk = client.post(url, json={"base_revision_id": base_id,
                                        "requirements": {**rules, "width_mm": 11000}})
        assert shrunk.status_code == 422
        assert "wall_bounds" in {d["code"] for d in shrunk.json()["details"]}

        unchanged = client.post(url, json={"base_revision_id": base_id, "requirements": rules})
        assert unchanged.status_code == 422 and unchanged.json()["code"] == "no_change"

        grown = client.post(url, json={"base_revision_id": base_id, "requirements": {
            **rules, "width_mm": 13000, "seat_count": None,
            "checks": {**rules["checks"], "fixtures_clear_of_each_other": False},
        }})
        assert grown.status_code == 200
        state = client.get(f"/api/revisions/{grown.json()['active_revision_id']}/state").json()
        assert state["drawing"]["boundary"] == {"width_mm": 13000, "height_mm": 9000}
        assert state["requirements"]["seat_count"] is None
        assert client.get(f"/api/projects/{project['id']}/history").json()["entries"][-1]["label"] == (
            "Changed plan rules: footprint 13000 × 9000 mm, no seat target, fixtures may overlap")

        neither = client.post(url, json={"base_revision_id": base_id})
        assert neither.status_code == 422


def test_room_plan_previews_shared_planner_and_commits_through_edits(tmp_path):
    app = create_app(tmp_path, lambda *_: ScriptedProvider.from_fixture(SCRIPT))
    with local_client(app) as client:
        project = client.post("/api/projects", json=project_payload()).json()
        base_id = project["active_revision_id"]
        room = {"host_room_id": "room_kitchen", "name": "TOILET", "side": "east", "size_mm": 2000}
        plan = client.post(f"/api/projects/{project['id']}/room-plan",
                           json={"base_revision_id": base_id, "room": room})
        assert plan.status_code == 200, plan.json()
        assert plan.json()["valid"] is True and plan.json()["room_id"] == "room_toilet"
        assert client.get(f"/api/projects/{project['id']}").json()["active_revision_id"] == base_id

        committed = client.post(f"/api/projects/{project['id']}/edits", json={
            "base_revision_id": base_id, "batch": {"operations": plan.json()["operations"]}})
        assert committed.status_code == 200, committed.json()
        state = client.get(f"/api/revisions/{committed.json()['active_revision_id']}/state").json()
        assert "TOILET" in {r["name"] for r in state["drawing"]["rooms"]}

        too_big = client.post(f"/api/projects/{project['id']}/room-plan", json={
            "base_revision_id": base_id, "room": {**room, "size_mm": 20000}})
        assert too_big.status_code == 422 and too_big.json()["code"] == "invalid_room"
