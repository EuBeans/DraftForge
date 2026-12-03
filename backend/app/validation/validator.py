from itertools import combinations
from math import dist

from shapely.geometry import Point, box
from shapely.ops import unary_union

from ..domain.drawing import Drawing, Requirements
from ..domain.entities import Model, Symbol, TYPES
from ..geometry.spatial import TOL, custom_fixture_footprint, footprint, overlap, room_footprint
from ..geometry.walls import wall_pieces
from .rules import requirement_issues


class Issue(Model):
    code: str
    entity_ids: list[str]
    message: str
    severity: str = "error"


class InvalidDrawing(ValueError):
    def __init__(self, issues: list[Issue]):
        self.issues = issues
        super().__init__("; ".join(f"{i.code}: {i.message} ({', '.join(i.entity_ids)})" for i in issues))


def _mm(value: float) -> str:
    return f"{round(value, 1):g}"


def _extent(shape) -> str:
    x0, y0, x1, y1 = shape.bounds
    return f"x {_mm(x0)}..{_mm(x1)}, y {_mm(y0)}..{_mm(y1)}"


def _overshoot(inner, outer) -> str:
    """Name each side of `outer` that `inner` crosses and by how much."""
    x0, y0, x1, y1 = inner.bounds
    u0, v0, u1, v1 = outer.bounds
    sides = [
        (u0 - x0, f"west edge x={_mm(u0)}"), (x1 - u1, f"east edge x={_mm(u1)}"),
        (v0 - y0, f"south edge y={_mm(v0)}"), (y1 - v1, f"north edge y={_mm(v1)}"),
    ]
    return ", ".join(f"{_mm(amount)} mm past the {side}" for amount, side in sides if amount > TOL)


def _move_hint(inner, outer, position, walls=None) -> str:
    """Exact position that brings `inner`'s bounding box inside the wall-free part of `outer`."""
    clear = outer.difference(walls) if walls is not None and not walls.is_empty else outer
    if clear.is_empty:
        return ""
    x0, y0, x1, y1 = inner.bounds
    u0, v0, u1, v1 = clear.bounds
    if x1 - x0 > u1 - u0 + TOL or y1 - y0 > v1 - v0 + TOL:
        return "; it is larger than that area in this rotation, so rotate, resize or move it elsewhere"
    dx = max(u0 - x0, 0) - max(x1 - u1, 0)
    dy = max(v0 - y0, 0) - max(y1 - v1, 0)
    return f"; to fit, set position to [{_mm(position[0] + dx)}, {_mm(position[1] + dy)}]"


def _penetration(a, b) -> str:
    x0, y0, x1, y1 = a.bounds
    u0, v0, u1, v1 = b.bounds
    return (f"{_mm(min(x1, u1) - max(x0, u0))} x {_mm(min(y1, v1) - max(y0, v0))} mm "
            f"at x {_mm(max(x0, u0))}..{_mm(min(x1, u1))}, y {_mm(max(y0, v0))}..{_mm(min(y1, v1))}")


def _interior_overlap(a, b) -> bool:
    intersection = a.intersection(b)
    if intersection.is_empty:
        return False
    x0, y0, x1, y1 = intersection.bounds
    return x1 - x0 > TOL and y1 - y0 > TOL


def validate(d: Drawing, req: Requirements, catalog: dict[str, Symbol]) -> None:
    issues = []

    def error(code, message, *ids):
        issues.append(Issue(code=code, message=message, entity_ids=list(ids)))

    w, h = d.boundary.width_mm, d.boundary.height_mm
    bounds = box(-TOL, -TOL, w + TOL, h + TOL)
    outline = box(0, 0, w, h)

    ids = set()
    for kind in TYPES:
        for e in getattr(d, kind + "s"):
            if e.id in ids:
                error("duplicate_id", f"ID {e.id} is used more than once; IDs must be globally unique", e.id)
            ids.add(e.id)

    walls = {}
    solids = []
    for wall in d.walls:
        if (wall.start == wall.end or
                (wall.start[0] != wall.end[0] and wall.start[1] != wall.end[1])):
            error("wall_axis", f"Wall runs {list(wall.start)} to {list(wall.end)}; it must be "
                  "horizontal or vertical with nonzero length", wall.id)
            continue
        walls[wall.id] = wall
        solid, = wall_pieces(wall, d, cut=False)
        solids.append((wall.id, solid))
        if not bounds.covers(solid):
            error("wall_bounds", f"Wall faces span {_extent(solid)}, {_overshoot(solid, outline)} "
                  f"of the {_mm(w)} x {_mm(h)} mm boundary; inset the centreline by half the "
                  "thickness", wall.id)
    if not walls:
        error("missing_wall", "A finished drawing needs walls")
    for (aid, a), (bid, b) in combinations(solids, 2):
        wa, wb = walls[aid], walls[bid]
        if (wa.start[0] == wa.end[0]) == (wb.start[0] == wb.end[0]):
            # Compare unextended runs; the corner extensions are intentional joins.
            horizontal = wa.start[1] == wa.end[1]
            axis = 0 if horizontal else 1
            a0, a1 = sorted((wa.start[axis], wa.end[axis]))
            b0, b1 = sorted((wb.start[axis], wb.end[axis]))
            if min(a1, b1) - max(a0, b0) > TOL and overlap(a, b):
                error("wall_overlap", f"Parallel wall bodies {aid} and {bid} overlap by "
                      f"{_penetration(a, b)}", aid, bid)
        else:
            for endpoint in (wa.start, wa.end):
                gap = Point(endpoint).distance(b)
                join_tolerance = (wa.thickness_mm + wb.thickness_mm) / 2
                if TOL < gap < join_tolerance:
                    error(
                        "wall_junction",
                        f"Wall endpoint {list(endpoint)} is {_mm(gap)} mm short of "
                        f"perpendicular wall {bid}; extend it to meet the wall body",
                        aid, bid,
                    )
            for endpoint in (wb.start, wb.end):
                gap = Point(endpoint).distance(a)
                join_tolerance = (wa.thickness_mm + wb.thickness_mm) / 2
                if TOL < gap < join_tolerance:
                    error(
                        "wall_junction",
                        f"Wall endpoint {list(endpoint)} is {_mm(gap)} mm short of "
                        f"perpendicular wall {aid}; extend it to meet the wall body",
                        bid, aid,
                    )

    intervals = {}
    for opening in (*d.doors, *d.windows):
        wall = walls.get(opening.wall_id)
        if wall is None:
            error("opening_host", f"Host wall {opening.wall_id} does not exist or is invalid",
                  opening.id, opening.wall_id)
            continue
        end = opening.offset_mm + opening.width_mm
        length = dist(wall.start, wall.end)
        if end > length + TOL:
            error("opening_length", f"Opening spans {_mm(opening.offset_mm)}..{_mm(end)} mm along "
                  f"{wall.id}, which is {_mm(length)} mm long; it is {_mm(end - length)} mm too far",
                  opening.id, wall.id)
        for start2, end2, key in intervals.setdefault(wall.id, []):
            if min(end2, end) - max(start2, opening.offset_mm) > TOL:
                error("opening_overlap", f"Opening spans {_mm(opening.offset_mm)}..{_mm(end)} mm along "
                      f"{wall.id}; {key} already spans {_mm(start2)}..{_mm(end2)} mm",
                      opening.id, key)
        intervals[wall.id].append((opening.offset_mm, end, opening.id))

    def check_overlap(key, shape, others, code, hint=""):
        for other, rect in others:
            if _interior_overlap(shape, rect):
                error(code, f"{key} ({_extent(shape)}) overlaps {other} ({_extent(rect)}) by "
                      f"{_penetration(shape, rect)}{hint}", key, other)

    checks = req.checks
    rooms = {}
    for room in d.rooms:
        if any(a >= b for a, b in zip(room.min, room.max)):
            error("room_size", f"Room min {list(room.min)} must be below and left of max "
                  f"{list(room.max)}", room.id)
            continue
        shape = room_footprint(room)
        if not shape.is_valid or shape.area <= TOL * TOL:
            error("room_outline", "Room outline must be a simple, nonzero polygon", room.id)
            continue
        if not bounds.covers(shape):
            error("room_bounds", f"Room spans {_extent(shape)}, {_overshoot(shape, outline)}", room.id)
        if checks.rooms_clear_of_walls:
            check_overlap(room.id, shape, solids, "room_wall")
        if checks.rooms_clear_of_each_other:
            check_overlap(room.id, shape, rooms.items(), "room_overlap")
        rooms[room.id] = shape

    blocks = []
    seats = 0
    walls = unary_union([solid for _, solid in solids])
    for b in d.blocks:
        if b.block_id not in catalog:
            error("unknown_block", f"block_id {b.block_id} is not in the approved catalog; use one "
                  f"of: {', '.join(sorted(catalog))}", b.id)
            continue
        spec = catalog[b.block_id]
        shape = footprint(b, spec)
        if not bounds.covers(shape):
            error("block_bounds", f"Footprint spans {_extent(shape)}, {_overshoot(shape, outline)}"
                  f"{_move_hint(shape, outline, b.position, walls)}", b.id)
        if b.room_id and b.room_id not in rooms:
            error("block_room", f"Assigned room {b.room_id} does not exist", b.id, b.room_id)
        elif (checks.fixtures_inside_rooms and b.room_id
              and not rooms[b.room_id].buffer(TOL, join_style="mitre").covers(shape)):
            error("block_room", f"Footprint spans {_extent(shape)}, "
                  f"{_overshoot(shape, rooms[b.room_id])} of room {b.room_id} "
                  f"({_extent(rooms[b.room_id])})"
                  f"{_move_hint(shape, rooms[b.room_id], b.position, walls)}", b.id, b.room_id)
        if checks.fixtures_clear_of_walls:
            room = rooms.get(b.room_id) if b.room_id else None
            check_overlap(b.id, shape, solids, "block_wall",
                          _move_hint(shape, room, b.position, walls) if room is not None else "")
        if checks.fixtures_clear_of_each_other:
            check_overlap(b.id, shape, blocks, "block_overlap")
        blocks.append((b.id, shape))
        seats += spec.seat_count

    for fixture in d.custom_fixtures:
        shape = custom_fixture_footprint(fixture)
        if not bounds.covers(shape):
            error("custom_fixture_bounds",
                  f"Footprint spans {_extent(shape)}, {_overshoot(shape, outline)}"
                  f"{_move_hint(shape, outline, fixture.position, walls)}", fixture.id)
        if fixture.room_id and fixture.room_id not in rooms:
            error("custom_fixture_room",
                  f"Assigned room {fixture.room_id} does not exist", fixture.id, fixture.room_id)
        elif (checks.fixtures_inside_rooms and fixture.room_id
              and not rooms[fixture.room_id].buffer(TOL, join_style="mitre").covers(shape)):
            error("custom_fixture_room", f"Footprint spans {_extent(shape)}, "
                  f"{_overshoot(shape, rooms[fixture.room_id])} of room {fixture.room_id} "
                  f"({_extent(rooms[fixture.room_id])})"
                  f"{_move_hint(shape, rooms[fixture.room_id], fixture.position, walls)}", fixture.id, fixture.room_id)
        if checks.fixtures_clear_of_walls:
            room = rooms.get(fixture.room_id) if fixture.room_id else None
            check_overlap(fixture.id, shape, solids, "custom_fixture_wall",
                          _move_hint(shape, room, fixture.position, walls) if room is not None else "")
        if checks.fixtures_clear_of_each_other:
            check_overlap(fixture.id, shape, blocks, "custom_fixture_overlap")
        blocks.append((fixture.id, shape))

    for code, message in requirement_issues(d, req, seats):
        error(code, message)
    for dim in d.dimensions:
        if dim.start == dim.end or not all(bounds.covers(Point(p)) for p in (dim.start, dim.end)):
            error("dimension_points", f"Dimension points {list(dim.start)} and {list(dim.end)} must "
                  f"be distinct and inside 0..{_mm(w)} x 0..{_mm(h)} mm", dim.id)
    for a in d.annotations:
        if not bounds.covers(Point(a.position)):
            error("annotation_bounds", f"Annotation anchor {list(a.position)} is outside "
                  f"0..{_mm(w)} x 0..{_mm(h)} mm", a.id)
    if issues:
        raise InvalidDrawing(issues)
