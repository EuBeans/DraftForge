from ..domain.drawing import Drawing, Requirements
from ..geometry.spatial import TOL


def requirement_issues(d: Drawing, req: Requirements, seats: int):
    if (abs(d.boundary.width_mm - req.width_mm) > TOL
            or abs(d.boundary.height_mm - req.height_mm) > TOL):
        yield "footprint_size", (
            f"Boundary is {d.boundary.width_mm:g} x {d.boundary.height_mm:g} mm; locked footprint is "
            f"{req.width_mm:g} x {req.height_mm:g} mm")
    if req.seat_count is not None and seats != req.seat_count:
        yield "seat_count", f"Expected {req.seat_count} seats, found {seats}"
    for required, present, label in [
        (req.required_room_names, {r.name for r in d.rooms}, "room"),
        (req.required_block_ids, {b.block_id for b in d.blocks}, "block"),
        (req.required_door_ids, {o.id for o in d.doors}, "door"),
    ]:
        for missing in sorted(set(required) - present):
            yield "missing_" + label, f"Required {label} missing: {missing}"
