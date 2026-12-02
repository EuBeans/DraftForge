import json
from math import dist
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal, Self

from ezdxf.lldxf.const import DXFError
from pydantic import model_validator

from ..cad.blocks import catalog as load_catalog
from ..cad.exporter import export
from ..domain.drawing import Drawing, Requirements
from ..domain.entities import Model, TYPES
from ..domain.operations import Batch, working_copy
from ..geometry.spatial import footprint
from ..llm.base import ToolCall, ToolDefinition, ToolResult
from ..validation.validator import InvalidDrawing, Issue, validate


class NoArgs(Model):
    pass


class MeasureInput(Model):
    entity_id: str | None = None
    points: tuple[tuple[float, float], tuple[float, float]] | None = None

    @model_validator(mode="after")
    def choose_measurement(self) -> Self:
        if (self.entity_id is None) == (self.points is None):
            raise ValueError("provide either entity_id or two points")
        return self


class BlocksInput(Model):
    category: Literal["furniture", "equipment"] | None = None


OPERATIONS_HINT = (
    'Call apply_operations again with "operations" as a JSON array of complete entities, e.g. '
    '{"operations": [{"action": "update", "entity_type": "block", "entity": {"id": "B1", '
    '"block_id": "table_4", "position": [4500, 3000], "rotation_deg": 0, "room_id": "R1"}}]}.'
)


class ToolRegistry:
    """Dispatch only declared, typed CAD tools; never exposes OS or network access."""

    def __init__(self, drawing: Drawing, requirements: Requirements):
        self.drawing = drawing
        self.requirements = requirements
        self.catalog = load_catalog()
        self.definitions = [
            self._definition("get_drawing_state", "Return the current canonical drawing and locked requirements.", NoArgs),
            self._definition("apply_operations", "Apply an atomic typed batch and accept it only if final geometry validates.", Batch),
            self._definition("get_available_blocks", "List fixed-size approved furniture/equipment symbols.", BlocksInput),
            self._definition("measure_geometry", "Measure a straight-line distance or a named entity.", MeasureInput),
            self._definition("validate_drawing", "Run deterministic final geometry and locked-requirement checks.", NoArgs),
            self._definition("render_preview", "Render and audit a temporary local DXF/SVG/PDF preview.", NoArgs),
        ]
        self._dispatch = {
            "get_drawing_state": self._get_drawing_state,
            "apply_operations": self._apply_operations,
            "get_available_blocks": self._get_available_blocks,
            "measure_geometry": self._measure_geometry,
            "validate_drawing": self._validate_drawing,
            "render_preview": self._render_preview,
        }

    @staticmethod
    def _definition(name: str, description: str, model: type[Model]) -> ToolDefinition:
        schema = model.model_json_schema()
        schema["additionalProperties"] = False
        return ToolDefinition(name=name, description=description, input_schema=schema)

    def dispatch(self, call: ToolCall) -> ToolResult:
        handler = self._dispatch.get(call.name)
        if handler is None:
            return self._error(call, "unknown_tool", f"Tool is not allowlisted: {call.name}")
        if call.arguments_error is not None:
            return self._error(call, "input", f"Malformed tool arguments: {call.arguments_error}")
        try:
            payload = handler(call.arguments)
        except InvalidDrawing as exc:
            return ToolResult(
                call_id=call.id,
                is_error=True,
                payload={"ok": False, "error_category": "validation",
                         "issues": [i.model_dump() for i in exc.issues]},
            )
        except (ValueError, TypeError, DXFError) as exc:
            return self._error(call, "input", str(exc))
        return ToolResult(call_id=call.id, payload={"ok": True, "data": payload, "issues": []})

    @staticmethod
    def _error(call: ToolCall, category: str, message: str) -> ToolResult:
        issue = Issue(code=category, entity_ids=[], message=message)
        return ToolResult(call_id=call.id, is_error=True,
                          payload={"ok": False, "error_category": category,
                                   "issues": [issue.model_dump()]})

    def _get_drawing_state(self, args):
        NoArgs.model_validate_json(json.dumps(args))
        return {"drawing": self.drawing.model_dump(mode="json", exclude_none=True),
                "requirements": self.requirements.model_dump(mode="json")}

    def _apply_operations(self, args):
        operations = args.get("operations") if isinstance(args, dict) else None
        if operations is None:
            raise ValueError("apply_operations was called without an 'operations' argument. " + OPERATIONS_HINT)
        if isinstance(operations, str):
            raise ValueError("'operations' arrived as text that is not valid JSON; check that every "
                             "{ and [ is closed. " + OPERATIONS_HINT)
        batch = Batch.model_validate_json(json.dumps(args))
        candidate = working_copy(self.drawing, batch)
        validate(candidate, self.requirements, self.catalog)
        self.drawing = candidate
        return {"applied": len(batch.operations),
                "entity_ids": [op.entity.id if hasattr(op, "entity") else op.id
                               for op in batch.operations]}

    def _get_available_blocks(self, args):
        options = BlocksInput.model_validate_json(json.dumps(args))
        return {"blocks": [
            item.model_dump(mode="json") for item in self.catalog.values()
            if options.category is None or item.category == options.category
        ]}

    def _measure_geometry(self, args):
        measure = MeasureInput.model_validate_json(json.dumps(args))
        if measure.points is not None:
            return {"kind": "distance", "value_mm": dist(*measure.points)}
        for kind in TYPES:
            entity = next((e for e in getattr(self.drawing, kind + "s")
                           if e.id == measure.entity_id), None)
            if entity is None:
                continue
            if kind == "wall":
                return {"kind": "length", "value_mm": dist(entity.start, entity.end)}
            if kind in ("door", "window"):
                return {"kind": "opening_width", "value_mm": entity.width_mm}
            if kind == "room":
                return {"kind": "area", "value_mm2":
                        (entity.max[0] - entity.min[0]) * (entity.max[1] - entity.min[1])}
            if kind == "block":
                rect = footprint(entity, self.catalog[entity.block_id])
                return {"kind": "bounds", "value_mm": list(rect.bounds)}
            if kind == "dimension":
                return {"kind": "length", "value_mm": dist(entity.start, entity.end)}
        raise ValueError(f"Unknown measurable entity: {measure.entity_id}")

    def _validate_drawing(self, args):
        NoArgs.model_validate_json(json.dumps(args))
        validate(self.drawing, self.requirements, self.catalog)
        return {"valid": True}

    def _render_preview(self, args):
        NoArgs.model_validate_json(json.dumps(args))
        with TemporaryDirectory(prefix="draftforge-preview-") as directory:
            export(self.drawing, self.catalog, Path(directory))
        return {"rendered": True, "bounds_mm": [
            self.drawing.boundary.width_mm, self.drawing.boundary.height_mm
        ]}
