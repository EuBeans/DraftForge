"""Editable R2013 model space and two vector sheets derived from the audited DXF."""

import ezdxf
from ezdxf.enums import TextEntityAlignment
from shapely import union_all

from ..domain.drawing import Drawing
from ..domain.entities import Symbol
from ..geometry.openings import door_geometry
from ..geometry.walls import on_wall, wall_pieces
from .blocks import define_symbol, rectangle
from .dimensions import add_dimensions

NOTE = "PRELIMINARY — NOT FOR CONSTRUCTION"
LAYERS = {"A-WALL": 50, "A-ROOM": 13, "A-DOOR": 25, "A-GLAZ": 18, "A-FURN": 18,
          "A-EQPM": 25, "A-ANNO": 18, "A-DIMS": 13, "A-NOTE": 25}


def build(d: Drawing, catalog: dict[str, Symbol]):
    doc = ezdxf.new("R2013", units=ezdxf.units.MM)
    doc.linetypes.new("DASHED", dxfattribs={"description": "Dashed", "pattern": [100.0, -50.0]})
    for name, weight in LAYERS.items():
        attrs = {"lineweight": weight, "color": 7}
        if name == "A-ROOM":
            attrs["linetype"] = "DASHED"
        doc.layers.new(name, dxfattribs=attrs)
    doc.styles.get("Standard").dxf.font = "DejaVuSans.ttf"
    space = doc.modelspace()
    wall_solids = {
        style: union_all([
            piece for wall in d.walls if wall.line_style == style
            for piece in wall_pieces(wall, d, cut=True)
        ])
        for style in ("continuous", "dashed")
    }
    for style, solids in wall_solids.items():
        for polygon in getattr(solids, "geoms", (solids,)):
            if polygon.is_empty:
                continue
            for ring in [polygon.exterior, *polygon.interiors]:
                space.add_lwpolyline(
                    list(ring.coords)[:-1], close=True,
                    dxfattribs={"layer": "A-WALL", "linetype": style.upper()},
                )
    walls = {w.id: w for w in d.walls}
    for room in d.rooms:
        points = room.outline or [
            room.min, (room.max[0], room.min[1]), room.max, (room.min[0], room.max[1]),
        ]
        if room.hatch != "none":
            hatch = space.add_hatch(color=8, dxfattribs={"layer": "A-ROOM"})
            if room.hatch == "solid":
                hatch.set_solid_fill(color=8, style=1)
            else:
                hatch.set_pattern_fill("ANSI31", color=8, scale=100)
            hatch.paths.add_polyline_path(points, is_closed=True)
        space.add_lwpolyline(
            points, close=True,
            dxfattribs={"layer": "A-ROOM", "linetype": room.line_style.upper()},
        )
    for o in d.windows:
        w = walls[o.wall_id]
        for transverse in (-w.thickness_mm / 4, w.thickness_mm / 4):
            space.add_line(on_wall(w, o.offset_mm, transverse),
                           on_wall(w, o.offset_mm + o.width_mm, transverse),
                           dxfattribs={"layer": "A-GLAZ"})
    for o in d.doors:
        hinge, leaf, angles = door_geometry(o, walls[o.wall_id])
        space.add_line(hinge, leaf, dxfattribs={"layer": "A-DOOR"})
        space.add_arc(hinge, o.width_mm, *angles, dxfattribs={"layer": "A-DOOR"})
    for spec in catalog.values():
        define_symbol(doc, spec)
    for b in d.blocks:
        layer = "A-FURN" if catalog[b.block_id].category == "furniture" else "A-EQPM"
        space.add_blockref(b.block_id, b.position, dxfattribs={"rotation": b.rotation_deg, "layer": layer})
    for index, fixture in enumerate(d.custom_fixtures, start=1):
        symbol_id = f"DF_CUSTOM_FIXTURE_{index:03d}"
        symbol = doc.blocks.new(symbol_id)
        if fixture.shape == "circle":
            symbol.add_circle((0, 0), fixture.width_mm / 2)
        else:
            rectangle(symbol, -fixture.width_mm / 2, -fixture.depth_mm / 2,
                      fixture.width_mm, fixture.depth_mm)
        layer = "A-FURN" if fixture.category == "furniture" else "A-EQPM"
        space.add_blockref(
            symbol_id, fixture.position,
            dxfattribs={"rotation": fixture.rotation_deg, "layer": layer},
        )
    for a in d.annotations:
        space.add_text(a.text, dxfattribs={"layer": "A-ANNO", "height": 135}).set_placement(
            a.position, align=TextEntityAlignment.MIDDLE_CENTER)
    add_dimensions(doc, d.dimensions)
    space.add_text(f"{NOTE}   |   NTS", dxfattribs={"layer": "A-NOTE", "height": 195}).set_placement(
        (0, d.boundary.height_mm + 450))
    doc.set_modelspace_vport(height=d.boundary.height_mm * 1.4,
                             center=(d.boundary.width_mm / 2, d.boundary.height_mm / 2))
    return doc


