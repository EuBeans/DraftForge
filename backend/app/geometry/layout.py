"""Deterministic layout helpers shared by the canvas UI (via the API) and the AI tool registry."""

import re
from math import hypot
from typing import Literal

from pydantic import Field
from shapely.geometry import Point, box

from ..domain.drawing import Drawing
from ..domain.entities import (
    Annotation, Block, CustomFixture, Door, Id, Label, Model, Room, Size, Symbol, Wall,
)
from ..domain.operations import Put
from .spatial import TOL, custom_fixture_footprint, footprint, overlap, rectangular_footprint, room_footprint
from .walls import wall_pieces

MIN_ROOM_MM = 300
DEFAULT_DOOR_MM = 900
SEARCH_STEP_MM = 50

Side = Literal["north", "south", "east", "west"]


class RoomRequest(Model):
    host_room_id: Id = Field(description="Existing room to split; the new room takes one side of it.")
    name: Label
    side: Side = Field(description="Side of the host room the new room occupies (north = max y).")
    size_mm: Size = Field(description="Clear depth of the new room measured inward from that side.")
    partition_mm: Size = 150
    door: bool = True


class RoomPlan(Model):
    room_id: str
    operations: list[Put]
    moved_ids: list[str]
    unplaced_ids: list[str]


def _unique(base: str, taken: set[str]) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", base.lower()).strip("_") or "room"
    candidate, n = slug, 2
    while candidate in taken:
        candidate, n = f"{slug}_{n}", n + 1
    taken.add(candidate)
    return candidate


def _all_ids(drawing: Drawing) -> set[str]:
    return {e.id for kind in ("walls", "rooms", "doors", "windows", "blocks", "custom_fixtures",
                              "annotations", "dimensions") for e in getattr(drawing, kind)}


def _shape(entity, catalog: dict[str, Symbol]):
    if isinstance(entity, Block):
        return footprint(entity, catalog[entity.block_id])
    return custom_fixture_footprint(entity)


def _size(entity, catalog: dict[str, Symbol]) -> tuple[float, float]:
    if isinstance(entity, Block):
        spec = catalog[entity.block_id]
        return spec.width_mm, spec.height_mm
    return entity.width_mm, entity.depth_mm


def _fixtures(drawing: Drawing, catalog: dict[str, Symbol]):
    return [b for b in drawing.blocks if b.block_id in catalog] + list(drawing.custom_fixtures)


def free_position(drawing: Drawing, catalog: dict[str, Symbol], fixture: Block | CustomFixture,
                  room: Room, *, obstacles: list | None = None):
    """Nearest position (and quarter turn) inside `room` where the fixture clears walls and fixtures."""
    area = room_footprint(room)
    if obstacles is None:
        obstacles = [_shape(f, catalog) for f in _fixtures(drawing, catalog) if f.id != fixture.id]
    obstacles = obstacles + [next(wall_pieces(w, drawing, cut=False)) for w in drawing.walls]
    width, depth = _size(fixture, catalog)
    ox, oy = fixture.position
    best = None
    rotations = [fixture.rotation_deg] + [r for r in (0, 90, 180, 270) if r != fixture.rotation_deg]
    for rotation in rotations:
        w, h = (depth, width) if rotation in (90, 270) else (width, depth)
        x0, y0, x1, y1 = room.min[0] + w / 2, room.min[1] + h / 2, room.max[0] - w / 2, room.max[1] - h / 2
        if x0 > x1 + TOL or y0 > y1 + TOL:
            continue
        xs = _steps(x0, x1)
        ys = _steps(y0, y1)
        for x in xs:
            for y in ys:
                rect = rectangular_footprint((x, y), width, depth, rotation)
                if not area.buffer(TOL, join_style="mitre").covers(rect):
                    continue
                if any(overlap(rect, other) for other in obstacles):
                    continue
                # Prefer keeping the original orientation over a slightly shorter move.
                score = hypot(x - ox, y - oy) + (0 if rotation == fixture.rotation_deg else 1e6)
                if best is None or score < best[0]:
                    best = (score, (round(x, 1), round(y, 1)), rotation)
        if best is not None and best[2] == fixture.rotation_deg:
            break
    return None if best is None else (best[1], best[2])


def _steps(lo: float, hi: float) -> list[float]:
    if hi - lo < TOL:
        return [(lo + hi) / 2]
    count = int((hi - lo) // SEARCH_STEP_MM)
    return [lo + i * SEARCH_STEP_MM for i in range(count + 1)] + [hi]


def carve_room(drawing: Drawing, catalog: dict[str, Symbol], request: RoomRequest) -> RoomPlan:
    """Split a host room with a partition wall, then relocate fixtures that no longer fit."""
    host = next((r for r in drawing.rooms if r.id == request.host_room_id), None)
    if host is None:
        raise ValueError(f"Unknown host room: {request.host_room_id}")
    if host.outline is not None:
        raise ValueError("The automatic room-splitting tool currently requires a rectangular host room.")
    twin = next((r for r in drawing.rooms if r.name.strip().lower() == request.name.strip().lower()), None)
    if twin is not None:
        raise ValueError(f"A room named {twin.name} already exists ({twin.id}); use a distinct name "
                         f"such as '{request.name.strip()} 2' if another one is really wanted")
    (x0, y0), (x1, y1) = host.min, host.max
    t, size = request.partition_mm, request.size_mm
    span = (y1 - y0) if request.side in ("north", "south") else (x1 - x0)
    if size < MIN_ROOM_MM or span - size - t < MIN_ROOM_MM:
        raise ValueError(
            f"{host.name} is {x1 - x0:g} x {y1 - y0:g} mm; a {size:g} mm {request.side} room plus a "
            f"{t:g} mm partition must leave both rooms at least {MIN_ROOM_MM} mm deep "
            f"(maximum {span - t - MIN_ROOM_MM:g} mm)")
    if request.side == "north":
        c = y1 - size - t / 2
        new_min, new_max, kept = (x0, y1 - size), (x1, y1), ((x0, y0), (x1, c - t / 2))
        start, end = (x0, c), (x1, c)
    elif request.side == "south":
        c = y0 + size + t / 2
        new_min, new_max, kept = (x0, y0), (x1, y0 + size), ((x0, c + t / 2), (x1, y1))
        start, end = (x0, c), (x1, c)
    elif request.side == "east":
        c = x1 - size - t / 2
        new_min, new_max, kept = (x1 - size, y0), (x1, y1), ((x0, y0), (c - t / 2, y1))
        start, end = (c, y0), (c, y1)
    else:
        c = x0 + size + t / 2
        new_min, new_max, kept = (x0, y0), (x0 + size, y1), ((c + t / 2, y0), (x1, y1))
        start, end = (c, y0), (c, y1)

    taken = _all_ids(drawing)
    room_id = _unique(f"room_{request.name}", taken)
    slug = room_id.removeprefix("room_")
    wall = Wall(id=_unique(f"wall_{slug}", taken), start=start, end=end, thickness_mm=t)
    new_room = Room(id=room_id, name=request.name, min=new_min, max=new_max)
    shrunk = host.model_copy(update={"min": kept[0], "max": kept[1]})
    ops: list[Put] = [
        Put(action="update", entity_type="room", entity=shrunk),
        Put(action="create", entity_type="wall", entity=wall),
        Put(action="create", entity_type="room", entity=new_room),
        Put(action="create", entity_type="annotation", entity=Annotation(
            id=_unique(f"label_{slug}", taken), text=request.name,
            position=(round((new_min[0] + new_max[0]) / 2, 1), round((new_min[1] + new_max[1]) / 2, 1)))),
    ]
    length = abs(end[0] - start[0]) + abs(end[1] - start[1])
    if request.door and length >= MIN_ROOM_MM:
        width = min(DEFAULT_DOOR_MM, length - 100)
        ops.append(Put(action="create", entity_type="door", entity=Door(
            id=_unique(f"door_{slug}", taken), wall_id=wall.id,
            offset_mm=round((length - width) / 2, 1), width_mm=width, swing="left_in")))

    carved = box(*new_min, *new_max)
    shrunk_shape = box(*shrunk.min, *shrunk.max)
    for note in drawing.annotations:
        if note.text.upper().startswith(host.name.upper()) and carved.buffer(t).covers(Point(note.position)):
            ops.append(Put(action="update", entity_type="annotation", entity=note.model_copy(update={
                "position": (round((shrunk.min[0] + shrunk.max[0]) / 2, 1),
                             round((shrunk.min[1] + shrunk.max[1]) / 2, 1))})))

    after = drawing.model_copy(update={"walls": [*drawing.walls, wall]})
    wall_body = next(wall_pieces(wall, after, cut=False))
    fixtures = _fixtures(drawing, catalog)
    hosted = [f for f in fixtures if f.room_id == host.id
              or (f.room_id is None and box(*host.min, *host.max).covers(_shape(f, catalog)))]
    displaced = [f for f in hosted if not shrunk_shape.buffer(TOL, join_style="mitre").covers(_shape(f, catalog))
                 or overlap(_shape(f, catalog), wall_body)]
    placed = {f.id: _shape(f, catalog) for f in fixtures if f not in displaced}
    moved, unplaced = [], []
    for fixture in sorted(displaced, key=lambda f: -_shape(f, catalog).area):
        spot = free_position(after, catalog, fixture, shrunk, obstacles=list(placed.values()))
        if spot is None:
            unplaced.append(fixture.id)
            continue
        updated = fixture.model_copy(update={"position": spot[0], "rotation_deg": spot[1]})
        placed[fixture.id] = _shape(updated, catalog)
        moved.append(fixture.id)
        kind = "block" if isinstance(fixture, Block) else "custom_fixture"
        ops.append(Put(action="update", entity_type=kind, entity=updated))
    return RoomPlan(room_id=room_id, operations=ops, moved_ids=moved, unplaced_ids=unplaced)
