import re
import shutil
from math import dist
from pathlib import Path
from uuid import UUID, uuid4

from ezdxf.lldxf.const import DXFError
from sqlalchemy.exc import SQLAlchemyError

from ..application.artifacts import publish_bundle
from ..cad.blocks import catalog
from ..domain.drawing import Drawing, Requirements, with_footprint
from ..domain.entities import Annotation, Block, CustomFixture, Dimension, Door, Room, Wall, Window
from ..domain.operations import Batch, Delete, working_copy
from ..persistence.repository import Repository
from ..validation.validator import InvalidDrawing, validate
from .errors import ApplicationError


def _entity_name(entity) -> str:
    if isinstance(entity, (CustomFixture, Room)):
        return entity.name
    if isinstance(entity, Annotation):
        return f"“{entity.text}”"
    if isinstance(entity, (Wall, Dimension)):
        return f"{dist(entity.start, entity.end):g} mm"
    if isinstance(entity, (Door, Window)):
        return f"{entity.width_mm:g} mm"
    return entity.id


_GENERATED_ID = re.compile(r"[A-Za-z_]+_[0-9a-f]{32}")
_COLLECTIONS = {CustomFixture: "custom_fixtures", Room: "rooms", Wall: "walls", Dimension: "dimensions",
                Door: "doors", Window: "windows"}


def _resized(entity, base: Drawing) -> bool:
    previous = next((item for item in getattr(base, _COLLECTIONS.get(type(entity), ""), [])
                     if item.id == entity.id), None)
    if previous is None:
        return False
    if isinstance(entity, CustomFixture):
        return (previous.width_mm, previous.depth_mm) != (entity.width_mm, entity.depth_mm)
    if isinstance(entity, Room):
        return (previous.max[0] - previous.min[0], previous.max[1] - previous.min[1]) != (
            entity.max[0] - entity.min[0], entity.max[1] - entity.min[1])
    if isinstance(entity, (Wall, Dimension)):
        return dist(previous.start, previous.end) != dist(entity.start, entity.end)
    if isinstance(entity, (Door, Window)):
        return previous.width_mm != entity.width_mm
    return False


def _history_label(batch: Batch, base: Drawing) -> str:
    operations = batch.operations
    # A room is created together with its name label; describe it as one action.
    labelled_room = (len(operations) == 2 and all(op.action == "create" for op in operations)
                     and isinstance(operations[0].entity, Room)
                     and isinstance(operations[1].entity, Annotation))
    # A resize may also recentre a room label or keep a wall's openings in place.
    resize_with_followers = (len(operations) > 1 and all(op.action == "update" for op in operations)
                             and isinstance(operations[0].entity, (Room, Wall))
                             and all(isinstance(op.entity, (Annotation, Door, Window)) for op in operations[1:]))
    if len(operations) != 1 and not labelled_room and not resize_with_followers:
        return f"Drawing edit ({len(operations)} actions)"
    operation = operations[0]
    action = {"create": "Added", "update": "Edited", "delete": "Removed"}[operation.action]
    if operation.action == "update" and _resized(operation.entity, base):
        action = "Resized"
    kind = {"block": "fixture", "custom_fixture": "fixture", "annotation": "note"}.get(
        operation.entity_type, operation.entity_type)
    detail = ""
    if isinstance(operation, Delete):
        existing = next((item for item in getattr(base, operation.entity_type + "s")
                         if item.id == operation.id), None)
        name = (operation.id if existing is None else existing.block_id if isinstance(existing, Block)
                else _entity_name(existing))
    elif operation.action == "create" and isinstance(operation.entity, Block):
        name = operation.entity.block_id
    else:
        entity = operation.entity
        name = _entity_name(entity) if operation.action == "create" or isinstance(
            entity, (CustomFixture, Room, Annotation, Wall, Dimension)) else entity.id
        if isinstance(entity, Block) and _GENERATED_ID.fullmatch(name):
            name = entity.block_id
        if isinstance(entity, Block):
            previous = next((item for item in base.blocks if item.id == entity.id), None)
            if previous and previous.position != entity.position:
                detail = f" · {entity.position[0]:g}, {entity.position[1]:g} mm"
            elif previous and previous.rotation_deg != entity.rotation_deg:
                detail = f" · rotation {entity.rotation_deg} deg"
        elif isinstance(entity, (Door, Window)):
            previous = next(
                (item for item in (base.doors if isinstance(entity, Door) else base.windows)
                 if item.id == entity.id),
                None,
            )
            if previous and previous.offset_mm != entity.offset_mm:
                detail = f" · offset {entity.offset_mm:g} mm"
            elif previous and previous.width_mm != entity.width_mm:
                detail = f" · width {entity.width_mm:g} mm"
        elif action == "Resized" and isinstance(entity, CustomFixture):
            detail = (f" · Ø {entity.width_mm:g} mm" if entity.shape == "circle"
                      else f" · {entity.width_mm:g} × {entity.depth_mm:g} mm")
        elif action == "Resized" and isinstance(entity, Room):
            detail = f" · {entity.max[0] - entity.min[0]:g} × {entity.max[1] - entity.min[1]:g} mm"
    # Workspace-generated IDs (kind_<uuid hex>) mean nothing to the user; drop them.
    if _GENERATED_ID.fullmatch(name):
        return f"{action} {kind}{detail}"
    return f"{action} {kind}: {name.replace('_', ' ')}{detail}"


_CHECK_LABELS = {
    "rooms_clear_of_walls": ("walls may cross rooms", "rooms must stay clear of walls"),
    "rooms_clear_of_each_other": ("rooms may overlap", "rooms may not overlap"),
    "fixtures_inside_rooms": ("fixtures may leave their room", "fixtures stay inside their room"),
    "fixtures_clear_of_walls": ("fixtures may touch walls", "fixtures stay clear of walls"),
    "fixtures_clear_of_each_other": ("fixtures may overlap", "fixtures may not overlap"),
}


def _rules_label(old: Requirements, new: Requirements) -> str:
    changes = []
    if (old.width_mm, old.height_mm) != (new.width_mm, new.height_mm):
        changes.append(f"footprint {new.width_mm:g} × {new.height_mm:g} mm")
    if old.seat_count != new.seat_count:
        changes.append("no seat target" if new.seat_count is None else f"{new.seat_count} seats")
    for field, noun in (("required_room_names", "room"), ("required_block_ids", "fixture"),
                        ("required_door_ids", "door")):
        before, after = set(getattr(old, field)), set(getattr(new, field))
        changes += [f"requires {noun} {item.replace('_', ' ')}" for item in sorted(after - before)]
        changes += [f"{noun} {item.replace('_', ' ')} optional" for item in sorted(before - after)]
    for field, (off, on) in _CHECK_LABELS.items():
        if getattr(old.checks, field) != getattr(new.checks, field):
            changes.append(on if getattr(new.checks, field) else off)
    if old.note != new.note:
        changes.append("note")
    shown = ", ".join(changes[:3]) + (f" (+{len(changes) - 3} more)" if len(changes) > 3 else "")
    return f"Changed plan rules: {shown}"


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
        self, *, project_id: str, base_revision_id: str, batch: Batch | None,
        requirements: Requirements | None = None,
    ) -> dict:
        project = self.repository.get_project(project_id)
        if project is None:
            raise ApplicationError(404, "project_not_found", "Project not found.")
        base = self.repository.get_revision(base_revision_id, project_id)
        if base is None:
            raise ApplicationError(404, "revision_not_found", "Base revision not found for this project.")
        base_requirements = Requirements.model_validate_json(base["requirements_json"])
        try:
            base_drawing = Drawing.model_validate_json(base["drawing_json"])
            candidate = working_copy(base_drawing, batch) if batch else base_drawing
        except ValueError as exc:
            raise ApplicationError(422, "invalid_operation", str(exc)) from exc
        if requirements is None:
            requirements = base_requirements
        else:
            candidate = with_footprint(candidate, requirements)
            if requirements == base_requirements and batch is None:
                raise ApplicationError(422, "no_change", "The plan rules are unchanged.")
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
            label = _history_label(batch, base_drawing) if batch else ""
            if requirements != base_requirements:
                rules = _rules_label(base_requirements, requirements)
                label = f"{rules} + {label[0].lower()}{label[1:]}" if label else rules
            return self.repository.commit_manual_revision(
                project_id=project_id,
                base_revision_id=base_revision_id,
                revision_id=revision_id,
                drawing_json=candidate.model_dump_json(exclude_none=True),
                requirements_json=requirements.model_dump_json(exclude_none=True),
                summary=label,
                history_label=label,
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
