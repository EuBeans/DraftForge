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
from ..geometry.layout import RoomRequest, carve_room, free_position
from ..geometry.spatial import TOL, custom_fixture_footprint, footprint, room_footprint
from ..geometry.walls import on_wall, wall_pieces
from ..llm.base import ToolCall, ToolDefinition, ToolResult
from ..validation.validator import InvalidDrawing, Issue, validate


class NoArgs(Model):
    pass


class PlanRulesInput(Requirements):
    operations: list[Operation] | None = Field(
        default=None, min_length=1, max_length=100,
        description="Optional edits applied atomically with the new rules, e.g. the tables that "
                    "a higher seat_count needs; same shape as apply_operations.",
    )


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


class FreePositionInput(Model):
    fixture_id: str = Field(description="Block or custom_fixture ID to relocate.")
    room_id: str | None = Field(default=None, description="Target room; defaults to the fixture's room.")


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
            self._definition(
                "get_drawing_state",
                "Return the current canonical drawing, plan rules (requirements) and the approved "
                "catalog blocks (id, name, size) you can place with block_id.",
                NoArgs,
            ),
            self._definition(
                "apply_operations",
                "Apply an atomic typed batch; accepted only if the final geometry validates. An update "
                "replaces the whole entity, so send every field. Supports catalog blocks and named "
                "custom_fixture entities with explicit width_mm and depth_mm (shape rectangle, or circle "
                "with width_mm equal to depth_mm as the diameter). Dimensions "
                "are independent annotations whose measured value comes from their endpoints. Copy, "
                "mirror and linear-array fixtures by creating complete entities in the same batch. Room "
                "line_style/hatch and wall line_style are editable canonical properties. On "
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
                "add_room",
                "Add a named room by splitting an existing host room: a partition wall with a door "
                "is placed size_mm in from the chosen side, the host room shrinks, and fixtures that "
                "no longer fit are moved to the nearest free spot in the host. This is the same "
                "planner the user's Add room dialog uses. If something still does not fit, nothing "
                "is applied and the result lists the proposed operations and the blocking issues.",
                RoomRequest,
            ),
            self._definition(
                "find_free_position",
                "Find the nearest position (and quarter turn) inside a room where a fixture clears "
                "walls and other fixtures. Use it to move fixtures out of the way.",
                FreePositionInput,
            ),
            self._definition(
                "update_plan_rules",
                "Replace the plan rules (requirements): footprint, seat count, required rooms/blocks/"
                "doors and the optional checks. The user can edit the same rules in the Plan rules "
                "dialog. Send the complete requirements object from get_drawing_state with your "
                "changes. width_mm and height_mm also resize the drawing boundary (origin stays at "
                "0,0). When the drawing must change to meet the new rules (e.g. more seats), pass "
                "those edits as operations so both apply together. Accepted only if the result "
                "validates under the new rules.",
                PlanRulesInput,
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
            "add_room": self._add_room,
            "find_free_position": self._find_free_position,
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
                "requirements": self.requirements.model_dump(mode="json"),
                "catalog_blocks": [
                    {"id": item.id, "description": item.description, "width_mm": item.width_mm,
                     "height_mm": item.height_mm}
                    for item in self.catalog.values()
                ]}

    def _apply_operations(self, args):
        operations = args.get("operations") if isinstance(args, dict) else None
        if operations is None:
            raise ValueError("apply_operations was called without an 'operations' argument. " + OPERATIONS_HINT)
        if isinstance(operations, str):
            args = {**args, "operations": _json_list(operations)}
        batch = Batch.model_validate_json(json.dumps(args))
        candidate = working_copy(self.drawing, batch)
        try:
            validate(candidate, self.requirements, self.catalog)
        except InvalidDrawing as exc:
            raise InvalidDrawing([*exc.issues, *_room_hint(batch.operations, exc.issues, self.drawing)]) from exc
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
        shape = room_footprint(room)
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
                     "width_mm": x1 - x0, "depth_mm": y1 - y0,
                     **({"outline_mm": [list(point) for point in room.outline]}
                        if room.outline is not None else {})},
            "walls": walls, "openings": openings, "fixtures": fixtures, "seat_count": seats,
            "fixture_area_mm2": occupied, "free_area_mm2": shape.area - occupied,
        }

    def _validate_drawing(self, args):
        if isinstance(args, dict) and isinstance(args.get("operations"), str):
            args = {**args, "operations": _json_list(args["operations"])}
        options = ValidateInput.model_validate_json(json.dumps(args))
        if options.operations is None:
            validate(self.drawing, self.requirements, self.catalog)
            return {"valid": True}
        candidate = working_copy(self.drawing, Batch(operations=options.operations))
        try:
            validate(candidate, self.requirements, self.catalog)
        except InvalidDrawing as exc:
            return {"valid": False, "dry_run": True}, [
                *exc.issues, *_room_hint(options.operations, exc.issues, self.drawing)]
        return {"valid": True, "dry_run": True}

    def _render_preview(self, args):
        NoArgs.model_validate_json(json.dumps(args))
        with TemporaryDirectory(prefix="draftforge-preview-") as directory:
            export(self.drawing, self.catalog, Path(directory))
        return {"rendered": True, "bounds_mm": [
            self.drawing.boundary.width_mm, self.drawing.boundary.height_mm
        ]}

    def _update_plan_rules(self, args):
        if isinstance(args, dict) and isinstance(args.get("operations"), str):
            args = {**args, "operations": _json_list(args["operations"])}
        update = PlanRulesInput.model_validate_json(json.dumps(args))
        requirements = Requirements.model_validate_json(update.model_dump_json(exclude={"operations"}))
        drawing = (working_copy(self.drawing, Batch(operations=update.operations))
                   if update.operations else self.drawing)
        candidate = with_footprint(drawing, requirements)
        validate(candidate, requirements, self.catalog)
        self.drawing, self.requirements = candidate, requirements
        return {"requirements": requirements.model_dump(mode="json")}

    def _add_room(self, args):
        request = RoomRequest.model_validate_json(json.dumps(args))
        plan = carve_room(self.drawing, self.catalog, request)
        candidate = working_copy(self.drawing, Batch(operations=plan.operations))
        try:
            validate(candidate, self.requirements, self.catalog)
        except InvalidDrawing as exc:
            return {"applied": False, "room_id": plan.room_id, "moved_ids": plan.moved_ids,
                    "unplaced_ids": plan.unplaced_ids,
                    "proposed_operations": [op.model_dump(mode="json", exclude_none=True)
                                            for op in plan.operations]}, exc.issues
        self.drawing = candidate
        return {"applied": True, "room_id": plan.room_id, "moved_ids": plan.moved_ids}

    def _find_free_position(self, args):
        query = FreePositionInput.model_validate_json(json.dumps(args))
        fixture = next((f for f in (*self.drawing.blocks, *self.drawing.custom_fixtures)
                        if f.id == query.fixture_id), None)
        if fixture is None:
            raise ValueError(f"Unknown fixture: {query.fixture_id}")
        room_id = query.room_id or fixture.room_id
        room = next((r for r in self.drawing.rooms if r.id == room_id), None)
        if room is None:
            raise ValueError("Give room_id; the fixture has no room")
        spot = free_position(self.drawing, self.catalog, fixture, room)
        if spot is None:
            return {"found": False, "room_id": room.id}
        return {"found": True, "room_id": room.id, "position": list(spot[0]), "rotation_deg": spot[1]}


def _room_hint(operations, issues, drawing) -> list[Issue]:
    """Steer a model that hand-builds a room inside an existing one to the deterministic planner."""
    rooms = [op.entity.id for op in operations
             if op.action == "create" and op.entity_type == "room"]
    if not rooms or not drawing.rooms or not any(set(rooms) & set(i.entity_ids) for i in issues):
        return []
    return [Issue(code="hint", entity_ids=rooms, severity="info", message=(
        "To add a room inside an existing one, call add_room(host_room_id, name, side, size_mm) "
        "instead: it shrinks the host, adds the partition wall and door, and moves fixtures "
        "that no longer fit."))]


def _json_list(text: str) -> list:
    """Some local models send the operations array JSON-encoded as a string; accept it if it parses."""
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        start = max(exc.pos - 60, 0)
        raise ValueError(
            f"'operations' is not valid JSON: {exc.msg} at character {exc.pos}, just after "
            f"{text[start:exc.pos]!r}. Every operation must be closed as "
            '{"action": ..., "entity_type": ..., "entity": {...}} before the next one starts. '
            + OPERATIONS_HINT) from None
    if not isinstance(value, list):
        raise ValueError("'operations' must be a JSON array. " + OPERATIONS_HINT)
    return value
