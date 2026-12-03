from shapely.geometry import Polygon, box

from ..domain.entities import Block, CustomFixture, Room, Symbol

TOL = 0.1  # mm


def rectangular_footprint(position, width: float, height: float, rotation_deg: int):
    if rotation_deg in (90, 270):
        width, height = height, width
    x, y = position
    return box(x - width / 2, y - height / 2, x + width / 2, y + height / 2)


def footprint(b: Block, spec: Symbol):
    return rectangular_footprint(b.position, spec.width_mm, spec.height_mm, b.rotation_deg)


def custom_fixture_footprint(fixture: CustomFixture):
    return rectangular_footprint(
        fixture.position, fixture.width_mm, fixture.depth_mm, fixture.rotation_deg,
    )


def room_footprint(room: Room):
    return Polygon(room.outline) if room.outline is not None else box(*room.min, *room.max)


def overlap(a, b) -> bool:
    """Linear penetration of two axis-aligned rectangles, not area in mm²."""
    x0, y0, x1, y1 = a.bounds
    u0, v0, u1, v1 = b.bounds
    return min(x1, u1) - max(x0, u0) > TOL and min(y1, v1) - max(y0, v0) > TOL
