from ezdxf.lldxf.const import DXFError
from pydantic import ValidationError

from ..agent.orchestrator import InferencePolicy, RunCoordinator, RunStatus
from ..domain.drawing import Drawing, Requirements
from ..llm.base import LLMProvider, ProviderError
from ..persistence.repository import Repository
from ..validation.validator import Issue
from .projects import ProjectService


async def execute_run(
    *,
    repository: Repository,
    projects: ProjectService,
    provider: LLMProvider,
    run: dict,
    policy: InferencePolicy,
    prompt: str,
    revision_id: str,
) -> None:
    run_id = run["id"]
    project_id = run["project_id"]
    output = projects.run_output_path(project_id, revision_id)
    repository.mark_run_running(run_id)

    try:
        health = await provider.health_check()
        if not health.available:
            issue = Issue(
                code="provider_unavailable", entity_ids=[], message=health.message,
            )
            repository.finish_run(
                run_id=run_id, status="failed", summary=health.message,
                issues=[issue.model_dump(mode="json")], revision_id=revision_id,
                drawing_json="", requirements_json="",
            )
            return

        drawing = Drawing.model_validate_json(run["drawing_json"])
        requirements = Requirements.model_validate_json(run["requirements_json"])
        result = await RunCoordinator(provider, policy=policy).run(
            prompt, drawing, requirements, output,
        )
        trace = [step.model_dump(mode="json") for step in result.trace]
        if result.status == RunStatus.SUCCEEDED:
            drawing_path = output / "drawing.json"
            requirements_path = output / "requirements.json"
            expected = (drawing_path, requirements_path, output / "drawing.dxf",
                        output / "preview.svg", output / "drawing.pdf")
            if not all(path.is_file() for path in expected):
                raise ValueError("A successful run did not publish the complete artifact bundle")
            saved_drawing = Drawing.model_validate_json(drawing_path.read_bytes())
            saved_requirements = Requirements.model_validate_json(requirements_path.read_bytes())
            repository.finish_run(
                run_id=run_id,
                status=result.status.value,
                summary=result.summary,
                issues=[issue.model_dump(mode="json") for issue in result.issues],
                revision_id=revision_id,
                drawing_json=saved_drawing.model_dump_json(exclude_none=True),
                requirements_json=saved_requirements.model_dump_json(exclude_none=True),
                trace=trace,
            )
            return

        projects.cleanup_candidate(project_id, revision_id)
        repository.finish_run(
            run_id=run_id,
            status=result.status.value,
            summary=result.summary,
            issues=[issue.model_dump(mode="json") for issue in result.issues],
            revision_id=revision_id,
            drawing_json="",
            requirements_json="",
            trace=trace,
        )
    except (ProviderError, OSError, ValueError, ValidationError, DXFError) as exc:
        projects.cleanup_candidate(project_id, revision_id)
        issue = Issue(code="run_error", entity_ids=[], message=str(exc))
        repository.finish_run(
            run_id=run_id,
            status="failed",
            summary="Run failed before a revision could be committed.",
            issues=[issue.model_dump(mode="json")],
            revision_id=revision_id,
            drawing_json="",
            requirements_json="",
        )
