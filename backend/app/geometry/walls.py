"""Shared centreline coordinates, opening gaps and catalog footprints."""

from math import dist

from shapely.geometry import box

from ..domain.drawing import Drawing
from ..domain.entities import Point, Wall


def on_wall(w: Wall, along: float, across: float = 0) -> Point:
    length = dist(w.start, w.end)
    dx, dy = ((b - a) / length for a, b in zip(w.start, w.end))
    return w.start[0] + along * dx - across * dy, w.start[1] + along * dy + across * dx


def wall_pieces(w: Wall, drawing: Drawing, *, cut: bool):
    length = dist(w.start, w.end)
    half = w.thickness_mm / 2
    # Fill the corner to the outer face of the other wall at shared end joints.
    def cap(p: Point) -> float:
        return max((v.thickness_mm / 2 for v in drawing.walls
                    if p in (v.start, v.end)
                    and (v.start[0] == v.end[0]) != (w.start[0] == w.end[0])), default=0)

    gaps = sorted((o.offset_mm, o.offset_mm + o.width_mm)
                  for o in (*drawing.doors, *drawing.windows) if cut and o.wall_id == w.id)
    cursor = -cap(w.start)
    for start, end in [*gaps, (length + cap(w.end), length)]:
        if start > cursor:
            yield box(*on_wall(w, cursor, -half), *on_wall(w, start, half))
        cursor = max(cursor, end)


