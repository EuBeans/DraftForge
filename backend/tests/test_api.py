import asyncio
import json
import time
from pathlib import Path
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
        expected = {e["id"] for key in ("walls", "rooms", "doors", "windows", "blocks")
                    for e in drawing[key]}
        entities = {e["id"]: e for e in body["entities"]}
        assert set(entities) == expected
        for entity in entities.values():
            assert len(entity["outline"]) >= 3
            assert all(0 <= x <= width and 0 <= y <= height for x, y in entity["outline"])
        # The south wall sits below the north wall because SVG y grows downward.
        south_y = max(y for _, y in entities["wall_s"]["outline"])
        north_y = max(y for _, y in entities["wall_n"]["outline"])
        assert south_y > north_y
        assert f'M {entities["wall_n"]["outline"][0][0]:.0f} ' in preview

        missing = client.get("/api/revisions/00000000-0000-0000-0000-000000000000/selection-map")
        assert missing.status_code == 404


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
