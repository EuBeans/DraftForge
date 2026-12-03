import asyncio
import logging
import os
from uuid import UUID, uuid4

from ezdxf.lldxf.const import DXFError
from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse
from sqlalchemy.exc import SQLAlchemyError

from ..agent.orchestrator import InferencePolicy
from ..cad.blocks import catalog
from ..cad.selection import selection_map
from ..application.errors import ApplicationError
from ..application.plan_drafts import PlanDraftCoordinator
from ..application.references import compose_prompt
from ..application.runs import execute_run
from ..domain.drawing import Drawing, Requirements
from ..domain.operations import Batch
from ..llm.base import ProviderError
from ..llm.factory import ProviderPolicyError, load_provider_configs
from ..validation.validator import Issue
from .schemas import (
    PolicyUpdate,
    ExportFormat,
    GenerateRequest,
    HistoryNavigateRequest,
    ManualEditRequest,
    PlanDraftAnswer,
    PlanDraftCreate,
    ProjectCreate,
    RestoreRequest,
    RoomPlanRequest,
)

router = APIRouter()
logger = logging.getLogger(__name__)


def _project(request: Request, project_id: UUID) -> dict:
    project = request.app.state.repository.get_project(str(project_id))
    if project is None:
        raise ApplicationError(404, "project_not_found", "Project not found.")
    return project


def _repository_problem(exc: Exception) -> ApplicationError:
    code = str(exc)
    if code == "project_not_found":
        return ApplicationError(404, code, "Project not found.")
    if code == "revision_not_found":
        return ApplicationError(404, code, "Revision not found for this project.")
    if code == "run_active":
        return ApplicationError(409, code, "A run is already active for this project.")
    if code == "stale_revision":
        return ApplicationError(409, code, "The drawing changed. Reload and try again.")
    if code == "history_changed":
        return ApplicationError(409, code, "The drawing history changed. Reload and try again.")
    if code == "history_inconsistent":
        return ApplicationError(409, code, "The saved drawing history is inconsistent.")
    if code.startswith("draft_"):
        return ApplicationError(409, code, "The plan draft is no longer in the expected state.")
    return ApplicationError(409, "revision_conflict", "The project changed before the operation completed.")


def _public_plan_draft(draft: dict) -> dict:
    candidate = None
    if draft["candidate_drawing_json"] and draft["candidate_requirements_json"]:
        candidate = {
            "drawing": Drawing.model_validate_json(draft["candidate_drawing_json"]).model_dump(mode="json"),
            "requirements": Requirements.model_validate_json(
                draft["candidate_requirements_json"],
            ).model_dump(mode="json"),
        }
    return {
        "id": draft["id"],
        "name": draft["name"],
        "inference_policy": draft["inference_policy"],
        "provider_id": draft["provider_id"],
        "model_id": draft["model_id"],
        "status": draft["status"],
        "messages": draft["messages"],
        "summary": draft["summary"],
        "issues": draft["issues"],
        "candidate": candidate,
        "created_at": draft["created_at"],
        "updated_at": draft["updated_at"],
    }


async def _execute_plan_draft(app, draft_id: str, provider, policy: InferencePolicy) -> None:
    repository = app.state.repository
    projects = app.state.projects
    repository.mark_plan_draft_running(draft_id)
    draft = repository.get_plan_draft(draft_id)
    if draft is None:
        raise LookupError("draft_not_found")
    health = await provider.health_check()
    if not health.available:
        issue = Issue(code="provider_unavailable", entity_ids=[], message=health.message)
        repository.finish_plan_draft(
            draft_id=draft_id, status="failed", summary=health.message,
            issues=[issue.model_dump(mode="json")], assistant_message=health.message,
        )
        return
    result = await PlanDraftCoordinator(provider, policy=policy).run(
        draft["messages"], projects.draft_output_path(draft_id),
    )
    repository.finish_plan_draft(
        draft_id=draft_id,
        status=result.status,
        summary=result.summary,
        issues=[issue.model_dump(mode="json") for issue in result.issues],
        drawing_json=(
            result.drawing.model_dump_json(exclude_none=True)
            if result.drawing is not None else None
        ),
        requirements_json=(
            result.requirements.model_dump_json(exclude_none=True)
            if result.requirements is not None else None
        ),
        assistant_message=result.question or result.summary,
    )


def _start_plan_draft_task(request: Request, draft_id: str, provider, policy: InferencePolicy) -> None:
    task = asyncio.create_task(_execute_plan_draft(request.app, draft_id, provider, policy))
    request.app.state.tasks.add(task)

    def finish_task(completed: asyncio.Task) -> None:
        request.app.state.tasks.discard(completed)
        if completed.cancelled():
            return
        error = completed.exception()
        if error is None:
            return
        logger.error(
            "Unhandled plan draft error for draft %s",
            draft_id,
            exc_info=(type(error), error, error.__traceback__),
        )
        request.app.state.projects.cleanup_plan_draft(draft_id)
        issue = Issue(
            code="internal_error", entity_ids=[],
            message="An unexpected server error prevented plan generation.",
        )
        try:
            request.app.state.repository.finish_plan_draft(
                draft_id=draft_id, status="failed", summary=issue.message,
                issues=[issue.model_dump(mode="json")], assistant_message=issue.message,
            )
        except SQLAlchemyError:
            logger.exception("Could not persist plan draft failure for %s", draft_id)

    task.add_done_callback(finish_task)


@router.post("/projects", status_code=201)
def create_project(body: ProjectCreate, request: Request):
    try:
        project = request.app.state.projects.create_project(
            body.name.strip(), body.inference_policy.value, body.drawing, body.requirements,
        )
    except ApplicationError:
        raise
    except (OSError, ValueError, DXFError) as exc:
        raise ApplicationError(500, "project_create_failed", str(exc)) from exc
    return project


@router.get("/projects")
def list_projects(request: Request):
    return {"projects": request.app.state.repository.list_projects()}


@router.get("/projects/{project_id}")
def get_project(project_id: UUID, request: Request):
    project = _project(request, project_id)
    revision = request.app.state.repository.get_revision(
        project["active_revision_id"], str(project_id),
    )
    active_run = (
        request.app.state.repository.get_run(project["active_run_id"])
        if project["active_run_id"] else None
    )
    return {
        **project,
        "active_revision": (
            {"id": revision["id"], "parent_revision_id": revision["parent_revision_id"],
             "created_at": revision["created_at"]}
            if revision else None
        ),
        "active_run": active_run,
        "messages": request.app.state.repository.list_messages(str(project_id)),
    }


@router.post("/projects/{project_id}/inference-policy")
def set_inference_policy(project_id: UUID, body: PolicyUpdate, request: Request):
    try:
        request.app.state.repository.set_inference_policy(str(project_id), body.inference_policy.value)
    except (LookupError, RuntimeError) as exc:
        raise _repository_problem(exc) from exc
    return get_project(project_id, request)


@router.post("/projects/{project_id}/generate", status_code=202)
async def generate(project_id: UUID, body: GenerateRequest, request: Request):
    project = _project(request, project_id)
    provider_id = body.provider_id
    policy = InferencePolicy(project["inference_policy"])
    try:
        provider = request.app.state.provider_factory(provider_id, policy)
    except ProviderPolicyError as exc:
        raise ApplicationError(403, "policy_denied", str(exc)) from exc
    except ProviderError as exc:
        raise ApplicationError(503, "provider_unavailable", str(exc)) from exc
    except ValueError as exc:
        raise ApplicationError(503, "provider_configuration", str(exc)) from exc

    prompt = body.prompt
    if body.references:
        base = request.app.state.repository.get_revision(
            str(body.base_revision_id), str(project_id),
        )
        if base is None:
            raise ApplicationError(404, "revision_not_found", "Base revision not found.")
        prompt = compose_prompt(
            body.prompt, Drawing.model_validate_json(base["drawing_json"]), body.references,
        )

    run_id = str(uuid4())
    revision_id = str(uuid4())
    try:
        run = request.app.state.repository.start_run(
            run_id=run_id,
            project_id=str(project_id),
            base_revision_id=str(body.base_revision_id),
            provider_id=provider_id,
            model_id=provider.model_id,
            prompt=prompt,
        )
    except (LookupError, RuntimeError) as exc:
        raise _repository_problem(exc) from exc

    task = asyncio.create_task(execute_run(
        repository=request.app.state.repository,
        projects=request.app.state.projects,
        provider=provider,
        run=run,
        policy=policy,
        prompt=prompt,
        revision_id=revision_id,
    ))
    request.app.state.tasks.add(task)

    def finish_task(completed: asyncio.Task) -> None:
        request.app.state.tasks.discard(completed)
        if completed.cancelled():
            return
        error = completed.exception()
        if error is None:
            return
        logger.error(
            "Unhandled generation task error for run %s",
            run_id,
            exc_info=(type(error), error, error.__traceback__),
        )
        request.app.state.projects.cleanup_candidate(str(project_id), revision_id)
        issue = Issue(
            code="internal_error", entity_ids=[],
            message="An unexpected server error prevented revision publication.",
        )
        try:
            request.app.state.repository.finish_run(
                run_id=run_id, status="failed", summary=issue.message,
                issues=[issue.model_dump(mode="json")], revision_id=revision_id,
                drawing_json="", requirements_json="",
            )
        except SQLAlchemyError:
            logger.exception("Could not persist failure status for run %s", run_id)

    task.add_done_callback(finish_task)
    return request.app.state.repository.get_run(run_id)


@router.post("/drafts", status_code=202)
async def create_plan_draft(body: PlanDraftCreate, request: Request):
    policy = InferencePolicy(body.inference_policy)
    try:
        provider = request.app.state.provider_factory(body.provider_id, policy)
    except ProviderPolicyError as exc:
        raise ApplicationError(403, "policy_denied", str(exc)) from exc
    except ProviderError as exc:
        raise ApplicationError(503, "provider_unavailable", str(exc)) from exc
    except ValueError as exc:
        raise ApplicationError(503, "provider_configuration", str(exc)) from exc

    draft_id = str(uuid4())
    draft = request.app.state.repository.create_plan_draft(
        draft_id=draft_id,
        name=body.name,
        inference_policy=policy.value,
        provider_id=provider.provider_id,
        model_id=provider.model_id,
        brief=body.brief,
    )
    _start_plan_draft_task(request, draft_id, provider, policy)
    return _public_plan_draft(draft)


@router.get("/drafts/{draft_id}")
def get_plan_draft(draft_id: UUID, request: Request):
    draft = request.app.state.repository.get_plan_draft(str(draft_id))
    if draft is None:
        raise ApplicationError(404, "draft_not_found", "Plan draft not found.")
    return _public_plan_draft(draft)


@router.post("/drafts/{draft_id}/answer", status_code=202)
async def answer_plan_draft(draft_id: UUID, body: PlanDraftAnswer, request: Request):
    draft_id = str(draft_id)
    draft = request.app.state.repository.get_plan_draft(draft_id)
    if draft is None:
        raise ApplicationError(404, "draft_not_found", "Plan draft not found.")
    try:
        provider = request.app.state.provider_factory(
            draft["provider_id"], InferencePolicy(draft["inference_policy"]),
        )
    except ProviderPolicyError as exc:
        raise ApplicationError(403, "policy_denied", str(exc)) from exc
    except (ProviderError, ValueError) as exc:
        raise ApplicationError(503, "provider_unavailable", str(exc)) from exc
    try:
        queued = request.app.state.repository.answer_plan_draft(draft_id, body.answer)
    except (LookupError, RuntimeError) as exc:
        raise _repository_problem(exc) from exc
    policy = InferencePolicy(queued["inference_policy"])
    _start_plan_draft_task(request, draft_id, provider, policy)
    return _public_plan_draft(queued)


@router.post("/drafts/{draft_id}/accept")
def accept_plan_draft(draft_id: UUID, request: Request):
    try:
        return request.app.state.projects.accept_plan_draft(str(draft_id))
    except ApplicationError:
        raise
    except (OSError, ValueError, DXFError, LookupError, RuntimeError) as exc:
        raise ApplicationError(500, "draft_accept_failed", str(exc)) from exc


@router.post("/drafts/{draft_id}/discard")
def discard_plan_draft(draft_id: UUID, request: Request):
    draft_id = str(draft_id)
    try:
        request.app.state.repository.mark_plan_draft_discarded(draft_id)
    except (LookupError, RuntimeError) as exc:
        raise _repository_problem(exc) from exc
    request.app.state.projects.cleanup_plan_draft(draft_id)
    return {"id": draft_id, "status": "discarded"}


@router.get("/drafts/{draft_id}/preview")
def plan_draft_preview(draft_id: UUID, request: Request):
    draft = request.app.state.repository.get_plan_draft(str(draft_id))
    if draft is None:
        raise ApplicationError(404, "draft_not_found", "Plan draft not found.")
    if draft["status"] != "review_required":
        raise ApplicationError(409, "draft_not_reviewable", "This plan draft has no review preview.")
    path = request.app.state.projects.draft_output_path(str(draft_id)) / "preview.svg"
    if not path.is_file():
        raise ApplicationError(404, "artifact_not_found", "The draft preview is unavailable.")
    return FileResponse(path, media_type="image/svg+xml", filename="draft-preview.svg")


@router.get("/runs/{run_id}")
def get_run(run_id: UUID, request: Request):
    run = request.app.state.repository.get_run(str(run_id))
    if run is None:
        raise ApplicationError(404, "run_not_found", "Run not found.")
    return run


@router.get("/projects/{project_id}/revisions")
def list_revisions(project_id: UUID, request: Request):
    _project(request, project_id)
    return {"revisions": request.app.state.repository.list_revisions(str(project_id))}


@router.get("/projects/{project_id}/history")
def get_history(project_id: UUID, request: Request):
    try:
        return request.app.state.repository.get_history(str(project_id))
    except (LookupError, RuntimeError) as exc:
        raise _repository_problem(exc) from exc


@router.post("/projects/{project_id}/history/navigate")
def navigate_history(project_id: UUID, body: HistoryNavigateRequest, request: Request):
    try:
        return request.app.state.repository.navigate_history(
            str(project_id), body.entry_id, body.base_revision_id,
        )
    except (LookupError, RuntimeError) as exc:
        raise _repository_problem(exc) from exc


@router.post("/projects/{project_id}/restore")
def restore(project_id: UUID, body: RestoreRequest, request: Request):
    try:
        return request.app.state.repository.restore_revision(
            str(project_id), str(body.revision_id), str(body.base_revision_id),
        )
    except (LookupError, RuntimeError) as exc:
        raise _repository_problem(exc) from exc


@router.post("/projects/{project_id}/edits")
def manual_edit(project_id: UUID, body: ManualEditRequest, request: Request):
    try:
        return request.app.state.projects.manual_edit(
            project_id=str(project_id),
            base_revision_id=body.base_revision_id,
            batch=body.batch,
            requirements=body.requirements,
        )
    except (LookupError, RuntimeError) as exc:
        raise _repository_problem(exc) from exc


@router.post("/projects/{project_id}/room-plan")
def plan_room(project_id: UUID, body: RoomPlanRequest, request: Request):
    """Dry-run the shared room planner; the client commits the operations through /edits."""
    return request.app.state.projects.plan_room(
        project_id=str(project_id), base_revision_id=body.base_revision_id, room=body.room,
    )


@router.get("/revisions/{revision_id}/preview")
def preview(revision_id: UUID, request: Request):
    revision = request.app.state.repository.get_revision(str(revision_id))
    if revision is None:
        raise ApplicationError(404, "revision_not_found", "Revision not found.")
    path = request.app.state.projects.artifact_file(
        revision["project_id"], str(revision_id), "preview.svg",
    )
    return FileResponse(path, media_type="image/svg+xml", filename="preview.svg")


@router.get("/revisions/{revision_id}/state")
def revision_state(revision_id: UUID, request: Request):
    revision = request.app.state.repository.get_revision(str(revision_id))
    if revision is None:
        raise ApplicationError(404, "revision_not_found", "Revision not found.")
    return {
        "revision_id": str(revision_id),
        "drawing": Drawing.model_validate_json(revision["drawing_json"]).model_dump(mode="json"),
        "requirements": Requirements.model_validate_json(
            revision["requirements_json"],
        ).model_dump(mode="json"),
    }


@router.get("/revisions/{revision_id}/selection-map")
def revision_selection_map(revision_id: UUID, request: Request):
    revision = request.app.state.repository.get_revision(str(revision_id))
    if revision is None:
        raise ApplicationError(404, "revision_not_found", "Revision not found.")
    path = request.app.state.projects.artifact_file(
        revision["project_id"], str(revision_id), "drawing.dxf",
    )
    drawing = Drawing.model_validate_json(revision["drawing_json"])
    return {"revision_id": str(revision_id), **selection_map(drawing, catalog(), path)}


@router.get("/catalog/blocks")
def list_catalog_blocks():
    return {"blocks": [symbol.model_dump(mode="json") for symbol in catalog().values()]}


@router.get("/revisions/{revision_id}/export")
def export(revision_id: UUID, request: Request, format: ExportFormat = Query(...)):
    revision = request.app.state.repository.get_revision(str(revision_id))
    if revision is None:
        raise ApplicationError(404, "revision_not_found", "Revision not found.")
    filename = "drawing.dxf" if format == "dxf" else "drawing.pdf"
    media_type = (
        "application/dxf" if format == "dxf" else "application/pdf"
    )
    path = request.app.state.projects.artifact_file(
        revision["project_id"], str(revision_id), filename,
    )
    return FileResponse(path, media_type=media_type, filename=filename)


@router.get("/providers")
async def list_providers(request: Request):
    try:
        configs = load_provider_configs(os.environ)
    except ValueError as exc:
        raise ApplicationError(503, "provider_configuration", str(exc)) from exc
    return {"providers": [await _provider_entry(request, config) for config in configs]}


async def _provider_entry(request: Request, config) -> dict:
    entry = {
        "provider_id": config.provider,
        "model_id": config.model,
        "deployment_class": config.deployment_class,
        "capabilities": None,
        "health": {"available": None, "message": "Not checked."},
    }
    if config.deployment_class == "cloud":
        # Listing never contacts a cloud provider; a run checks health once the project allows cloud.
        entry["health"] = {
            "available": None,
            "message": "Cloud health is not probed by listing; use requires an explicitly authorized project.",
        }
        return entry
    try:
        provider = request.app.state.provider_factory(config.provider, InferencePolicy.LOCAL_ONLY)
        health = await provider.health_check()
    except (ProviderError, ValueError) as exc:
        entry["health"] = {"available": False, "message": str(exc)}
        return entry
    entry["health"] = health.model_dump(mode="json")
    entry["capabilities"] = provider.capabilities.model_dump(mode="json")
    return entry
