from math import atan2, degrees

from ..domain.entities import Door, Wall
from .walls import on_wall


def door_geometry(o: Door, w: Wall):
    left = o.swing.startswith("left")
    hinge_s = o.offset_mm if left else o.offset_mm + o.width_mm
    hinge = on_wall(w, hinge_s)
    closed = on_wall(w, hinge_s + (o.width_mm if left else -o.width_mm))
    leaf = on_wall(w, hinge_s, o.width_mm if o.swing.endswith("in") else -o.width_mm)
    angles = [degrees(atan2(y - hinge[1], x - hinge[0])) for x, y in (closed, leaf)]
    if (angles[1] - angles[0]) % 360 > 180:
        angles.reverse()
    return hinge, leaf, angles
