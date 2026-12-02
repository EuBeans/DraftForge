import shutil
from pathlib import Path
from uuid import UUID, uuid4

from ezdxf.lldxf.const import DXFError
from sqlalchemy.exc import SQLAlchemyError

from ..application.artifacts import publish_bundle
from ..cad.blocks import catalog
from ..domain.drawing import Drawing, Requirements
from ..domain.operations import Batch, working_copy
from ..persistence.repository import Repository
from ..validation.validator import InvalidDrawing, validate
from .errors import ApplicationError


class ProjectService:
    def __init__(self, repository: Repository, artifacts_root: Path):
        self.repository = repository
        self.artifacts_root = artifacts_root.resolve()

    def artifact_path(self, project_id: str, revision_id: str) -> Path:
        return self.artifacts_root / project_id / "revisions" / revision_id

    def draft_output_path(self, draft_id: str) -> Path:
        return self.artifacts_root / "drafts" / draft_id

    def create_project(
        self, name: str, inference_policy: str, drawing: Drawing, requirements: Requirements,
    ) -> dict:
        try:
            validate(drawing, requirements, catalog())
        except InvalidDrawing as exc:
            raise ApplicationError(
                422, "drawing_invalid", "The initial drawing failed validation.",
                [issue.model_dump(mode="json") for issue in exc.issues],
            ) from exc

        project_id, revision_id = str(uuid4()), str(uuid4())
        destination = self.artifact_path(project_id, revision_id)
        try:
            publish_bundle(drawing, requirements, catalog(), destination)
            return self.repository.create_project(
                project_id=project_id,
                revision_id=revision_id,
                name=name,
                inference_policy=inference_policy,
                drawing_json=drawing.model_dump_json(exclude_none=True),
                requirements_json=requirements.model_dump_json(exclude_none=True),
            )
        except (OSError, ValueError, DXFError, SQLAlchemyError):
            if destination.exists() and not destination.is_symlink():
                shutil.rmtree(destination)
            raise

    def run_output_path(self, project_id: str, revision_id: str) -> Path:
        return self.artifact_path(project_id, revision_id)

    def accept_plan_draft(self, draft_id: str) -> dict:
        draft = self.repository.get_plan_draft(draft_id)
        if draft is None:
            raise ApplicationError(404, "draft_not_found", "Plan draft not found.")
        if draft["status"] != "review_required":
            raise ApplicationError(409, "draft_not_reviewable", "This plan draft is not awaiting review.")
        drawing = Drawing.model_validate_json(draft["candidate_drawing_json"])
        requirements = Requirements.model_validate_json(draft["candidate_requirements_json"])
        try:
            validate(drawing, requirements, catalog())
        except InvalidDrawing as exc:
            raise ApplicationError(
                422, "drawing_invalid", "The plan candidate no longer passes validation.",
                [issue.model_dump(mode="json") for issue in exc.issues],
            ) from exc

        project_id, revision_id = str(uuid4()), str(uuid4())
        destination = self.artifact_path(project_id, revision_id)
        try:
            publish_bundle(drawing, requirements, catalog(), destination)
            return self.repository.accept_plan_draft(
                draft_id=draft_id,
                project_id=project_id,
                revision_id=revision_id,
                drawing_json=drawing.model_dump_json(exclude_none=True),
                requirements_json=requirements.model_dump_json(exclude_none=True),
            )
        except (OSError, ValueError, DXFError, SQLAlchemyError, LookupError, RuntimeError):
            if destination.exists() and not destination.is_symlink():
                shutil.rmtree(destination)
            raise

    def manual_edit(
        self, *, project_id: str, base_revision_id: str, batch: Batch,
    ) -> dict:
        project = self.repository.get_project(project_id)
        if project is None:
            raise ApplicationError(404, "project_not_found", "Project not found.")
        base = self.repository.get_revision(base_revision_id, project_id)
        if base is None:
            raise ApplicationError(404, "revision_not_found", "Base revision not found for this project.")
        candidate = working_copy(Drawing.model_validate_json(base["drawing_json"]), batch)
        requirements = Requirements.model_validate_json(base["requirements_json"])
        try:
            validate(candidate, requirements, catalog())
        except InvalidDrawing as exc:
            raise ApplicationError(
                422, "drawing_invalid", "The manual edit failed geometry or requirement checks.",
                [issue.model_dump(mode="json") for issue in exc.issues],
            ) from exc

        revision_id = str(uuid4())
        destination = self.artifact_path(project_id, revision_id)
        try:
            publish_bundle(candidate, requirements, catalog(), destination)
            return self.repository.commit_manual_revision(
                project_id=project_id,
                base_revision_id=base_revision_id,
                revision_id=revision_id,
                drawing_json=candidate.model_dump_json(exclude_none=True),
                requirements_json=requirements.model_dump_json(exclude_none=True),
                summary="Manual edit passed validation and was saved as a new revision.",
            )
        except (OSError, ValueError, DXFError, SQLAlchemyError, LookupError, RuntimeError):
            if destination.exists() and not destination.is_symlink():
                shutil.rmtree(destination)
            raise

    def cleanup_candidate(self, project_id: str, revision_id: str) -> None:
        path = self.artifact_path(project_id, revision_id)
        if (
            path.exists() and not path.is_symlink()
            and path.resolve().is_relative_to(self.artifacts_root)
        ):
            shutil.rmtree(path)

    def cleanup_plan_draft(self, draft_id: str) -> None:
        path = self.draft_output_path(draft_id)
        if (
            path.exists() and not path.is_symlink()
            and path.resolve().is_relative_to(self.artifacts_root)
        ):
            shutil.rmtree(path)

    def reconcile_artifacts(self) -> None:
        inventory = self.repository.artifact_inventory()
        if not self.artifacts_root.is_dir():
            return
        for project_dir in self.artifacts_root.iterdir():
            if project_dir.is_symlink() or not project_dir.is_dir():
                continue
            try:
                project_id = str(UUID(project_dir.name))
            except ValueError:
                continue
            known_revisions = inventory.get(project_id)
            if known_revisions is None:
                shutil.rmtree(project_dir)
                continue
            revisions_dir = project_dir / "revisions"
            if not revisions_dir.is_dir() or revisions_dir.is_symlink():
                continue
            for revision_dir in revisions_dir.iterdir():
                if revision_dir.is_symlink():
                    continue
                if revision_dir.name.startswith(".draftforge-") and revision_dir.is_dir():
                    shutil.rmtree(revision_dir)
                    continue
                if not revision_dir.is_dir():
                    continue
                try:
                    revision_id = str(UUID(revision_dir.name))
                except ValueError:
                    continue
                if revision_id not in known_revisions:
                    shutil.rmtree(revision_dir)

    def artifact_file(self, project_id: str, revision_id: str, filename: str) -> Path:
        path = self.artifact_path(project_id, revision_id) / filename
        root = self.artifacts_root.resolve()
        if not path.resolve().is_relative_to(root) or not path.is_file():
            raise ApplicationError(404, "artifact_not_found", "The requested artifact does not exist.")
        return path
