from collections import Counter
from math import dist, isclose
from pathlib import Path
from xml.etree import ElementTree

import ezdxf
import pymupdf
from ezdxf.addons.drawing import Frontend, RenderContext, config, layout, svg
from ezdxf.addons.drawing.pymupdf import PyMuPdfBackend
from ezdxf.math import Matrix44

from ..domain.drawing import Drawing
from ..domain.entities import Symbol
from .generator import LAYERS, NOTE, build


PAGE = layout.Page(297, 210, margins=layout.Margins.all(10))
RENDER_CONFIG = config.Configuration(background_policy=config.BackgroundPolicy.WHITE,
                                     color_policy=config.ColorPolicy.BLACK)


def render_preview(doc) -> tuple[str, Matrix44]:
    """Render the SVG sheet and return the model-to-viewBox placement matrix."""
    vector = svg.SVGBackend()
    Frontend(RenderContext(doc), vector, config=RENDER_CONFIG).draw_layout(doc.modelspace())
    text = vector.get_string(PAGE)
    if vector.transformation_matrix is None:
        raise ValueError("SVG renderer produced no placement matrix")
    return text, vector.transformation_matrix


def audit(path: Path, d: Drawing):
    doc = ezdxf.readfile(path)
    result = doc.audit()
    if result.errors or result.fixes:
        raise ValueError(f"DXF audit: {len(result.errors)} errors, {len(result.fixes)} fixes")
    space = doc.modelspace()
    inserts = Counter((e.dxf.name, tuple(e.dxf.insert)[:2], e.dxf.rotation)
                      for e in space.query("INSERT"))
    expected = Counter((b.block_id, b.position, b.rotation_deg) for b in d.blocks)
    expected.update(
        (f"DF_CUSTOM_FIXTURE_{index:03d}", fixture.position, fixture.rotation_deg)
        for index, fixture in enumerate(d.custom_fixtures, start=1)
    )
    measured = sorted(e.get_measurement() for e in space.query('DIMENSION[layer=="A-DIMS"]'))
    lengths = sorted(dist(dim.start, dim.end) for dim in d.dimensions)
    if not (doc.units == ezdxf.units.MM and all(name in doc.layers for name in LAYERS)
            and inserts == expected and len(measured) == len(lengths)
            and all(isclose(a, b, abs_tol=0.001) for a, b in zip(measured, lengths))
            and len(space.query('ARC[layer=="A-DOOR"]')) == len(d.doors)
            and len(space.query('LINE[layer=="A-GLAZ"]')) == 2 * len(d.windows)
            and Counter(e.dxf.text for e in space.query('TEXT[layer=="A-ANNO"]'))
            == Counter(a.text for a in d.annotations)
            and any(NOTE in e.dxf.text for e in space.query('TEXT[layer=="A-NOTE"]'))):
        raise ValueError("Reloaded DXF differs from validated drawing")
    return doc


def export(d: Drawing, catalog: dict[str, Symbol], directory: Path):
    path = directory / "drawing.dxf"
    build(d, catalog).saveas(path)
    doc = audit(path, d)
    preview_svg, _ = render_preview(doc)
    pdf = PyMuPdfBackend()
    Frontend(RenderContext(doc), pdf, config=RENDER_CONFIG).draw_layout(doc.modelspace())
    preview = directory / "preview.svg"
    preview.write_text(preview_svg, encoding="utf-8")
    if not ElementTree.parse(preview).findall(".//{http://www.w3.org/2000/svg}path"):
        raise ValueError("SVG has no drawn paths")
    sheet = directory / "drawing.pdf"
    sheet.write_bytes(pdf.get_pdf_bytes(PAGE))
    with pymupdf.open(sheet) as rendered:
        if rendered.page_count != 1 or not rendered[0].get_drawings():
            raise ValueError("PDF is not a single vector drawing sheet")
