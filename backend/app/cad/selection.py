"""Selectable entity outlines projected into the SVG preview's viewBox coordinates."""

from math import cos, radians, sin
from pathlib import Path
from xml.etree import ElementTree

import ezdxf
from ezdxf.math import Matrix44
from shapely.geometry import box

from ..domain.drawing import Drawing
from ..domain.entities import Symbol
from ..geometry.openings import door_geometry
from ..geometry.walls import on_wall, wall_pieces
from .exporter import render_preview

Outline = list[tuple[float, float]]


def _opening(wall, offset: float, width: float) -> Outline:
    half = wall.thickness_mm / 2
    return [on_wall(wall, offset, -half), on_wall(wall, offset + width, -half),
            on_wall(wall, offset + width, half), on_wall(wall, offset, half)]


def _door(door, wall) -> Outline:
    hinge, _, (start, end) = door_geometry(door, wall)
    sweep = (end - start) % 360
    arc = [(hinge[0] + door.width_mm * cos(radians(start + sweep * i / 8)),
            hinge[1] + door.width_mm * sin(radians(start + sweep * i / 8))) for i in range(9)]
    return [hinge, *arc]


def _block(block, spec: Symbol) -> Outline:
    angle = radians(block.rotation_deg)
    x, y = block.position
    corners = [(-spec.width_mm / 2, -spec.height_mm / 2), (spec.width_mm / 2, -spec.height_mm / 2),
               (spec.width_mm / 2, spec.height_mm / 2), (-spec.width_mm / 2, spec.height_mm / 2)]
    return [(x + u * cos(angle) - v * sin(angle), y + u * sin(angle) + v * cos(angle))
            for u, v in corners]


def model_outlines(d: Drawing, catalog: dict[str, Symbol]) -> list[dict]:
    walls = {w.id: w for w in d.walls}
    entities: list[dict] = []
    for room in d.rooms:
        rect = box(*room.min, *room.max)
        entities.append({"id": room.id, "kind": "room", "label": room.name,
                         "outline": list(rect.exterior.coords)[:-1]})
    for wall in d.walls:
        pieces = list(wall_pieces(wall, d, cut=False))
        outline = list(pieces[0].exterior.coords)[:-1] if pieces else []
        entities.append({"id": wall.id, "kind": "wall", "label": wall.id, "outline": outline})
    for door in d.doors:
        wall = walls[door.wall_id]
        entities.append({"id": door.id, "kind": "door", "label": door.id,
                         "outline": _door(door, wall),
                         "opening": _opening(wall, door.offset_mm, door.width_mm)})
    for window in d.windows:
        entities.append({"id": window.id, "kind": "window", "label": window.id,
                         "outline": _opening(walls[window.wall_id], window.offset_mm,
                                             window.width_mm)})
    for block in d.blocks:
        entities.append({"id": block.id, "kind": "block", "label": block.block_id,
                         "outline": _block(block, catalog[block.block_id])})
    return entities


def selection_map(d: Drawing, catalog: dict[str, Symbol], dxf_path: Path) -> dict:
    """Project entity outlines with the same placement used for the saved preview."""
    svg_text, matrix = render_preview(ezdxf.readfile(dxf_path))
    root = ElementTree.fromstring(svg_text)
    _, _, width, height = (float(v) for v in root.attrib["viewBox"].split())

    def project(points: Outline, m: Matrix44) -> list[list[float]]:
        return [[round(p.x, 1), round(p.y, 1)] for p in m.transform_vertices((x, y, 0)
                                                                              for x, y in points)]

    entities = []
    for entity in model_outlines(d, catalog):
        projected = {**entity, "outline": project(entity["outline"], matrix)}
        if "opening" in entity:
            projected["opening"] = project(entity["opening"], matrix)
        entities.append(projected)
    return {"view_box": [width, height], "entities": entities}
