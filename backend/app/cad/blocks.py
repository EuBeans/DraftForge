from ezdxf.enums import TextEntityAlignment

from ..config import FIXTURES
from ..domain.entities import Catalog, Symbol


def catalog() -> dict[str, Symbol]:
    data = Catalog.model_validate_json((FIXTURES / "block-catalog.json").read_bytes())
    return {s.id: s for s in data.blocks}


def rectangle(block, x, y, width, height):
    block.add_lwpolyline([(x, y), (x + width, y), (x + width, y + height),
                          (x, y + height)], close=True)


def define_symbol(doc, spec: Symbol):
    block = doc.blocks.new(spec.id)
    w, h = spec.width_mm, spec.height_mm
    if spec.id == "table_4":
        rectangle(block, -w / 2, -h / 4, w, h / 2)
        for x in (-w / 4, w / 4):
            for y in (-h / 2, h / 4):
                rectangle(block, x - w / 8, y, w / 4, h / 4)
    elif spec.id == "stair_straight":
        rectangle(block, -w / 2, -h / 2, w, h)
        for index in range(1, 12):
            y = -h / 2 + h * index / 12
            block.add_line((-w / 2, y), (w / 2, y))
        block.add_line((0, -h * 0.3), (0, h * 0.2))
        block.add_line((0, h * 0.2), (-w * 0.1, h * 0.08))
        block.add_line((0, h * 0.2), (w * 0.1, h * 0.08))
        block.add_text("UP", dxfattribs={"height": w * 0.12}).set_placement(
            (0, h * 0.34), align=TextEntityAlignment.MIDDLE_CENTER)
    elif spec.id == "column_square":
        rectangle(block, -w / 2, -h / 2, w, h)
        block.add_line((-w / 2, -h / 2), (w / 2, h / 2))
        block.add_line((-w / 2, h / 2), (w / 2, -h / 2))
    elif spec.id == "column_round":
        block.add_circle((0, 0), min(w, h) / 2)
    else:
        rectangle(block, -w / 2, -h / 2, w, h)
        if spec.id == "fridge":
            block.add_line((-w / 2, h / 3), (w / 2, h / 3))
        elif spec.id == "prep_counter":
            rectangle(block, -w * .44, -h * .35, w * .88, h * .7)
        elif spec.id in ("bed_single", "bed_double"):
            rectangle(block, -w / 2, -h / 2, w, h)
            rectangle(block, -w / 2, h * .34, w, h * .16)
            pillow_width = w * (.34 if spec.id == "bed_double" else .42)
            pillow_count = 2 if spec.id == "bed_double" else 1
            gap = w * .04
            total_width = pillow_count * pillow_width + (pillow_count - 1) * gap
            for index in range(pillow_count):
                x = -total_width / 2 + index * (pillow_width + gap)
                rectangle(block, x, h * .2, pillow_width, h * .1)
        elif spec.id == "sofa_2":
            rectangle(block, -w / 2, -h / 2, w, h)
            rectangle(block, -w * .34, -h * .3, w * .68, h * .53)
            block.add_line((0, -h * .3), (0, h * .23))
        elif spec.id == "desk":
            rectangle(block, -w / 2, -h / 2, w, h)
            block.add_line((-w * .4, h * .32), (w * .4, h * .32))
        elif spec.id == "chair":
            rectangle(block, -w / 2, -h / 2, w, h)
            rectangle(block, -w * .36, -h * .28, w * .72, h * .38)
            block.add_line((-w * .36, h * .2), (w * .36, h * .2))
        elif spec.id == "wardrobe":
            rectangle(block, -w / 2, -h / 2, w, h)
            block.add_line((0, -h / 2), (0, h / 2))
            block.add_circle((-w * .06, 0), min(w, h) * .015)
            block.add_circle((w * .06, 0), min(w, h) * .015)
        elif spec.id == "toilet":
            block.add_circle((0, -h * .1), min(w, h) * .28)
            rectangle(block, -w * .3, h * .15, w * .6, h * .25)
        elif spec.id == "sink":
            rectangle(block, -w / 2, -h / 2, w, h)
            block.add_circle((0, 0), min(w, h) * .3)
        else:
            raise ValueError(f"No approved symbol for {spec.id}")
