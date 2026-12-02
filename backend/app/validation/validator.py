from itertools import combinations
from math import dist

from shapely.geometry import Point, box

from ..domain.drawing import Drawing, Requirements
from ..domain.entities import Model, Symbol, TYPES
from ..geometry.spatial import TOL, footprint, overlap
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


def validate(d: Drawing, req: Requirements, catalog: dict[str, Symbol]) -> None:
    issues = []

    def error(code, message, *ids):
        issues.append(Issue(code=code, message=message, entity_ids=list(ids)))

    w, h = d.boundary.width_mm, d.boundary.height_mm
    bounds = box(-TOL, -TOL, w + TOL, h + TOL)

    ids = set()
    for kind in TYPES:
        for e in getattr(d, kind + "s"):
            if e.id in ids:
                error("duplicate_id", "IDs must be globally unique", e.id)
            ids.add(e.id)

    walls = {}
    solids = []
    for wall in d.walls:
        if (wall.start == wall.end or
                (wall.start[0] != wall.end[0] and wall.start[1] != wall.end[1])):
            error("wall_axis", "Expected a nonzero axis-aligned wall", wall.id)
            continue
        walls[wall.id] = wall
        solid, = wall_pieces(wall, d, cut=False)
        solids.append((wall.id, solid))
        if not bounds.covers(solid):
            error("wall_bounds", "Finished faces outside boundary", wall.id)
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
                error("wall_overlap", "Parallel wall bodies overlap", aid, bid)

    intervals = {}
    for opening in (*d.doors, *d.windows):
        wall = walls.get(opening.wall_id)
        if wall is None:
            error("opening_host", "Missing or invalid host", opening.id, opening.wall_id)
            continue
        end = opening.offset_mm + opening.width_mm
        if end > dist(wall.start, wall.end) + TOL:
            error("opening_length", "Opening exceeds host length", opening.id, wall.id)
        for start2, end2, key in intervals.setdefault(wall.id, []):
            if min(end2, end) - max(start2, opening.offset_mm) > TOL:
                error("opening_overlap", "Hosted openings overlap", opening.id, key)
        intervals[wall.id].append((opening.offset_mm, end, opening.id))

    def check_overlap(key, shape, others, code):
        for other, rect in others:
            if overlap(shape, rect):
                error(code, "Footprints overlap", key, other)

    rooms = {}
    for room in d.rooms:
        if any(a >= b for a, b in zip(room.min, room.max)):
            error("room_size", "Room needs increasing corners", room.id)
            continue
        shape = box(*room.min, *room.max)
        if not bounds.covers(shape):
            error("room_bounds", "Room outside drawing", room.id)
        check_overlap(room.id, shape, solids, "room_wall")
        check_overlap(room.id, shape, rooms.items(), "room_overlap")
        rooms[room.id] = shape

    blocks = []
    seats = 0
    for b in d.blocks:
        if b.block_id not in catalog:
            error("unknown_block", "Not in approved catalog", b.id)
            continue
        spec = catalog[b.block_id]
        shape = footprint(b, spec)
        if not bounds.covers(shape):
            error("block_bounds", "Block outside drawing", b.id)
        if b.room_id and (b.room_id not in rooms or
                          not rooms[b.room_id].buffer(TOL, join_style="mitre").covers(shape)):
            error("block_room", "Block not contained in assigned room", b.id, b.room_id)
        check_overlap(b.id, shape, solids, "block_wall")
        check_overlap(b.id, shape, blocks, "block_overlap")
        blocks.append((b.id, shape))
        seats += spec.seat_count

    for code, message in requirement_issues(d, req, seats):
        error(code, message)
    for dim in d.dimensions:
        if dim.start == dim.end or not all(bounds.covers(Point(p)) for p in (dim.start, dim.end)):
            error("dimension_points", "Dimension needs distinct in-bound measured points", dim.id)
    for a in d.annotations:
        if not bounds.covers(Point(a.position)):
            error("annotation_bounds", "Annotation anchor outside drawing", a.id)
    if issues:
        raise InvalidDrawing(issues)
