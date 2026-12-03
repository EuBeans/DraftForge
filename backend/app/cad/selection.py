"""Selectable entity outlines projected into the SVG preview's viewBox coordinates."""

from math import cos, pi, radians, sin
from pathlib import Path
from xml.etree import ElementTree

import ezdxf
from ezdxf.math import Matrix44
from shapely.geometry import box

from ..domain.drawing import Drawing
from ..domain.entities import CustomFixture, Symbol
from ..geometry.openings import door_geometry
from ..geometry.spatial import custom_fixture_footprint, room_footprint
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


def _custom_fixture(fixture: CustomFixture) -> Outline:
    if fixture.shape == "circle":
        x, y = fixture.position
        radius = fixture.width_mm / 2
        return [(x + radius * cos(2 * pi * i / 32), y + radius * sin(2 * pi * i / 32))
                for i in range(32)]
    rect = custom_fixture_footprint(fixture)
    x0, y0, x1, y1 = rect.bounds
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def _annotation(annotation) -> Outline:
    x, y = annotation.position
    half_height = 135 / 2
    half_width = max(135, len(annotation.text) * 135 * 0.6) / 2
    return [(x - half_width, y - half_height), (x + half_width, y - half_height),
            (x + half_width, y + half_height), (x - half_width, y + half_height)]


def _dimension(dimension) -> Outline:
    start, end = dimension.start, dimension.end
    length = ((end[0] - start[0]) ** 2 + (end[1] - start[1]) ** 2) ** 0.5
    if not length:
        return []
    normal = (-(end[1] - start[1]) / length, (end[0] - start[0]) / length)
    offset = (normal[0] * dimension.offset_mm, normal[1] * dimension.offset_mm)
    points = [(start[0] + offset[0], start[1] + offset[1]),
              (end[0] + offset[0], end[1] + offset[1])]
    bounds = box(min(p[0] for p in points) - 150, min(p[1] for p in points) - 150,
                 max(p[0] for p in points) + 150, max(p[1] for p in points) + 150)
    return list(bounds.exterior.coords)[:-1]


def model_outlines(d: Drawing, catalog: dict[str, Symbol]) -> list[dict]:
    walls = {w.id: w for w in d.walls}
    entities: list[dict] = []
    for room in d.rooms:
        rect = room_footprint(room)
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
    for fixture in d.custom_fixtures:
        entities.append({"id": fixture.id, "kind": "custom_fixture", "label": fixture.name,
                         "outline": _custom_fixture(fixture)})
    for annotation in d.annotations:
        entities.append({"id": annotation.id, "kind": "annotation", "label": annotation.text,
                         "outline": _annotation(annotation)})
    for dimension in d.dimensions:
        entities.append({"id": dimension.id, "kind": "dimension", "label": dimension.id,
                         "outline": _dimension(dimension)})
    return entities


def selection_map(d: Drawing, catalog: dict[str, Symbol], dxf_path: Path) -> dict:
    """Project entity outlines with the same placement used for the saved preview."""
    svg_text, matrix = render_preview(ezdxf.readfile(dxf_path))
    root = ElementTree.fromstring(svg_text)
    _, _, width, height = (float(v) for v in root.attrib["viewBox"].split())

    def project(points: Outline, m: Matrix44) -> list[list[float]]:
        return [[round(p.x, 1), round(p.y, 1)] for p in m.transform_vertices((x, y, 0)
                                                                              for x, y in points)]

    origin, unit_x, unit_y = matrix.transform_vertices(((0, 0, 0), (1, 0, 0), (0, 1, 0)))
    model_to_svg = [
        unit_x.x - origin.x, unit_x.y - origin.y,
        unit_y.x - origin.x, unit_y.y - origin.y,
        origin.x, origin.y,
    ]

    entities = []
    for entity in model_outlines(d, catalog):
        projected = {**entity, "outline": project(entity["outline"], matrix)}
        if "opening" in entity:
            projected["opening"] = project(entity["opening"], matrix)
        entities.append(projected)
    return {"view_box": [width, height], "model_to_svg": model_to_svg, "entities": entities}
