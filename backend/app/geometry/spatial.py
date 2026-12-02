from shapely.geometry import box

from ..domain.entities import Block, Symbol

TOL = 0.1  # mm


def footprint(b: Block, spec: Symbol):
    width, height = spec.width_mm, spec.height_mm
    if b.rotation_deg in (90, 270):
        width, height = height, width
    x, y = b.position
    return box(x - width / 2, y - height / 2, x + width / 2, y + height / 2)


def overlap(a, b) -> bool:
    """Linear penetration of two axis-aligned rectangles, not area in mm²."""
    x0, y0, x1, y1 = a.bounds
    u0, v0, u1, v1 = b.bounds
    return min(x1, u1) - max(x0, u0) > TOL and min(y1, v1) - max(y0, v0) > TOL
