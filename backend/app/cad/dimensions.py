from ..domain.entities import Dimension


def add_dimensions(doc, dimensions: list[Dimension]):
    style = doc.dimstyles.get("Standard")
    for key, value in dict(dimtxt=145, dimasz=100, dimgap=45, dimexo=40,
                           dimexe=65, dimdec=2, dimzin=8, dimtad=1).items():
        setattr(style.dxf, key, value)
    for dim in dimensions:
        doc.modelspace().add_aligned_dim(dim.start, dim.end, dim.offset_mm, dimstyle="Standard",
                                         dxfattribs={"layer": "A-DIMS"}).render()
