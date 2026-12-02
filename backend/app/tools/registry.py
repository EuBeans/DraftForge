import json
from math import dist
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal, Self

from ezdxf.lldxf.const import DXFError
from pydantic import Field, model_validator
from shapely.geometry import box
from shapely.ops import unary_union

from ..cad.blocks import catalog as load_catalog
from ..cad.exporter import export
from ..domain.drawing import Drawing, Requirements, with_footprint
from ..domain.entities import Model, Room, TYPES
from ..domain.operations import Batch, Operation, working_copy
from ..geometry.spatial import TOL, custom_fixture_footprint, footprint
from ..geometry.walls import on_wall, wall_pieces
from ..llm.base import ToolCall, ToolDefinition, ToolResult
from ..validation.validator import InvalidDrawing, Issue, validate


class NoArgs(Model):
    pass


class ValidateInput(Model):
    operations: list[Operation] | None = Field(
        default=None, min_length=1, max_length=100,
        description="Optional dry-run batch, same shape as apply_operations; never applied.",
    )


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
            self._definition("get_drawing_state", "Return the current canonical drawing and plan rules (requirements).", NoArgs),
            self._definition(
                "apply_operations",
                "Apply an atomic typed batch; accepted only if the final geometry validates. An update "
                "replaces the whole entity, so send every field. Supports catalog blocks and named "
                "custom_fixture entities with explicit width_mm and depth_mm (shape rectangle, or circle "
                "with width_mm equal to depth_mm as the diameter). Dimensions "
                "are independent annotations whose measured value comes from their endpoints. On "
                "failure nothing changes and each issue reports measured extents and overshoot.",
                Batch,
            ),
            self._definition(
                "get_available_blocks",
                "List fixed-size approved furniture/equipment symbols. For a one-off rectangular or round "
                "fixture with user-provided dimensions, create a custom_fixture operation instead.",
                BlocksInput,
            ),
            self._definition(
                "measure_geometry",
                "Measure two points, or an entity by ID: wall length, opening width, fixture bounds or "
                "dimension length. A room ID returns its bounds, bounding walls by side, openings, "
                    "catalog/custom fixture footprints, seats and free floor area. A custom fixture "
                    "measurement includes its width and depth.",
                MeasureInput,
            ),
            self._definition(
                "validate_drawing",
                "Run deterministic geometry and plan-rule checks on the current drawing. Pass "
                "optional operations to dry-run them (for example, test a fixture position) without "
                "applying anything.",
                ValidateInput,
            ),
            self._definition("render_preview", "Render and audit a temporary local DXF/SVG/PDF preview.", NoArgs),
            self._definition(
                "update_plan_rules",
                "Replace the plan rules (requirements) only when the user explicitly asks to change "
                "the footprint, seat count, required rooms/blocks/doors or the optional checks. Send "
                "the complete requirements object from get_drawing_state with your changes. width_mm "
                "and height_mm also resize the drawing boundary (origin stays at 0,0). Accepted only "
                "if the current drawing validates under the new rules.",
                Requirements,
            ),
        ]
        self._dispatch = {
            "get_drawing_state": self._get_drawing_state,
            "apply_operations": self._apply_operations,
            "get_available_blocks": self._get_available_blocks,
            "measure_geometry": self._measure_geometry,
            "validate_drawing": self._validate_drawing,
            "render_preview": self._render_preview,
            "update_plan_rules": self._update_plan_rules,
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
        issues: list[Issue] = []
        if isinstance(payload, tuple):
            payload, issues = payload
        return ToolResult(call_id=call.id, payload={
            "ok": True, "data": payload, "issues": [i.model_dump() for i in issues]})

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
                return self._room_summary(entity)
            if kind == "block":
                rect = footprint(entity, self.catalog[entity.block_id])
                return {"kind": "bounds", "value_mm": list(rect.bounds)}
            if kind == "custom_fixture":
                rect = custom_fixture_footprint(entity)
                return {
                    "kind": "custom_fixture",
                    "name": entity.name,
                    "shape": entity.shape,
                    "width_mm": entity.width_mm,
                    "depth_mm": entity.depth_mm,
                    "bounds_mm": list(rect.bounds),
                }
            if kind == "dimension":
                return {"kind": "length", "value_mm": dist(entity.start, entity.end)}
        raise ValueError(f"Unknown measurable entity: {measure.entity_id}")

    def _room_summary(self, room: Room):
        shape = box(*room.min, *room.max)
        x0, y0, x1, y1 = shape.bounds
        walls = []
        for wall in self.drawing.walls:
            solid, = wall_pieces(wall, self.drawing, cut=False)
            if solid.distance(shape) > TOL:
                continue
            u0, v0, u1, v1 = solid.bounds
            shared_x = min(u1, x1) - max(u0, x0)
            shared_y = min(v1, y1) - max(v0, y0)
            side = ("south" if v1 <= y0 + TOL else "north" if v0 >= y1 - TOL
                    else "west" if u1 <= x0 + TOL else "east" if u0 >= x1 - TOL else "inside")
            # Walls that only touch a corner do not bound the room.
            if (side in ("south", "north") and shared_x <= TOL) or (
                    side in ("west", "east") and shared_y <= TOL):
                continue
            walls.append({"id": wall.id, "side": side, "thickness_mm": wall.thickness_mm})
        hosts = {w.id: w for w in self.drawing.walls if any(item["id"] == w.id for item in walls)}
        openings = []
        for kind, items in (("door", self.drawing.doors), ("window", self.drawing.windows)):
            for opening in items:
                wall = hosts.get(opening.wall_id)
                if wall is None:
                    continue
                half = wall.thickness_mm / 2
                p = on_wall(wall, opening.offset_mm, -half)
                q = on_wall(wall, opening.offset_mm + opening.width_mm, half)
                gap = box(min(p[0], q[0]), min(p[1], q[1]), max(p[0], q[0]), max(p[1], q[1]))
                if gap.distance(shape) <= TOL:
                    openings.append({"id": opening.id, "type": kind, "wall_id": wall.id,
                                     "offset_mm": opening.offset_mm, "width_mm": opening.width_mm,
                                     "bounds_mm": list(gap.bounds)})
        fixtures, shapes, seats = [], [], 0
        for block in self.drawing.blocks:
            spec = self.catalog.get(block.block_id)
            if spec is None:
                continue
            rect = footprint(block, spec)
            if block.room_id != room.id and not shape.buffer(TOL).covers(rect):
                continue
            fixtures.append({"id": block.id, "block_id": block.block_id,
                             "position": list(block.position), "rotation_deg": block.rotation_deg,
                             "bounds_mm": list(rect.bounds), "seat_count": spec.seat_count})
            shapes.append(rect)
            seats += spec.seat_count
        for fixture in self.drawing.custom_fixtures:
            rect = custom_fixture_footprint(fixture)
            if fixture.room_id != room.id and not shape.buffer(TOL).covers(rect):
                continue
            fixtures.append({
                "id": fixture.id, "name": fixture.name, "category": fixture.category,
                "position": list(fixture.position), "rotation_deg": fixture.rotation_deg,
                "shape": fixture.shape, "width_mm": fixture.width_mm, "depth_mm": fixture.depth_mm,
                "bounds_mm": list(rect.bounds), "seat_count": 0,
            })
            shapes.append(rect)
        occupied = unary_union(shapes).intersection(shape).area if shapes else 0.0
        return {
            "kind": "area", "value_mm2": shape.area,
            "room": {"id": room.id, "name": room.name, "bounds_mm": [x0, y0, x1, y1],
                     "width_mm": x1 - x0, "depth_mm": y1 - y0},
            "walls": walls, "openings": openings, "fixtures": fixtures, "seat_count": seats,
            "fixture_area_mm2": occupied, "free_area_mm2": shape.area - occupied,
        }

    def _validate_drawing(self, args):
        options = ValidateInput.model_validate_json(json.dumps(args))
        if options.operations is None:
            validate(self.drawing, self.requirements, self.catalog)
            return {"valid": True}
        candidate = working_copy(self.drawing, Batch(operations=options.operations))
        try:
            validate(candidate, self.requirements, self.catalog)
        except InvalidDrawing as exc:
            return {"valid": False, "dry_run": True}, exc.issues
        return {"valid": True, "dry_run": True}

    def _render_preview(self, args):
        NoArgs.model_validate_json(json.dumps(args))
        with TemporaryDirectory(prefix="draftforge-preview-") as directory:
            export(self.drawing, self.catalog, Path(directory))
        return {"rendered": True, "bounds_mm": [
            self.drawing.boundary.width_mm, self.drawing.boundary.height_mm
        ]}

    def _update_plan_rules(self, args):
        requirements = Requirements.model_validate_json(json.dumps(args))
        candidate = with_footprint(self.drawing, requirements)
        validate(candidate, requirements, self.catalog)
        self.drawing, self.requirements = candidate, requirements
        return {"requirements": requirements.model_dump(mode="json")}
