import json
import socket
from xml.etree import ElementTree

import ezdxf
import pymupdf
import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError
from shapely.geometry import LineString, Point

from app.application import artifacts
from app.cad import exporter, generator
from app.cad.blocks import catalog
from app.config import FIXTURES as F
from app.cli import generate
from app.domain.drawing import Drawing, Requirements
from app.domain.operations import Batch, working_copy
from app.validation.validator import InvalidDrawing, validate

BASE = F / "restaurant-basic.json"
REQ = F / "requirements.json"
MOVE = F / "move-entrance.json"
CASES = json.loads((F / "negative-cases.json").read_bytes())["cases"]


def schema(name):
    s = json.loads((F.parent / "contracts" / f"{name}.schema.json").read_bytes())
    Draft202012Validator.check_schema(s)
    return Draft202012Validator(s)


def checked(raw):
    drawing = Drawing.model_validate_json(json.dumps(raw))
    validate(drawing, Requirements.model_validate_json(REQ.read_bytes()), catalog())
    return drawing


def test_fixture_contracts():
    drawing = json.loads(BASE.read_bytes())
    schema("drawing").validate(drawing)
    checked(drawing)
    ops = schema("operations")
    for batch in [json.loads(MOVE.read_bytes()), *(c["operations"] for c in CASES)]:
        ops.validate(batch)
        Batch.model_validate_json(json.dumps(batch))


def test_catalog_exports_general_building_fixtures():
    symbols = catalog()
    generic_ids = {
        "bed_single", "bed_double", "sofa_2", "desk", "chair",
        "wardrobe", "toilet", "sink",
    }
    assert generic_ids <= symbols.keys()

    doc = generator.build(Drawing.model_validate_json(BASE.read_bytes()), symbols)
    for symbol_id in generic_ids:
        assert len(list(doc.blocks.get(symbol_id))) >= 2
    assert not doc.audit().errors


@pytest.mark.parametrize("section,key,value", [
    ("blocks", "rotation_deg", False), ("blocks", "rotation_deg", 45),
    ("blocks", "room_id", None), ("rooms", "extra", 1), ("walls", "start", [1]),
    ("windows", "width_mm", "1200"), ("annotations", "text", ""),
])
def test_both_contracts_reject(section, key, value):
    raw = json.loads(BASE.read_bytes())
    raw[section][0][key] = value
    assert not schema("drawing").is_valid(raw)
    with pytest.raises(ValidationError):
        Drawing.model_validate_json(json.dumps(raw))
    op = {"operations": [{"action": "update", "entity_type": section[:-1], "entity": raw[section][0]}]}
    assert not schema("operations").is_valid(op)
    with pytest.raises(ValidationError):
        Batch.model_validate_json(json.dumps(op))


@pytest.mark.parametrize("case,code", zip(CASES, [
    "opening_length", "opening_host", "block_bounds", "block_overlap",
]), ids=[c["id"] for c in CASES])
def test_negative_revision_keeps_prior_snapshot(case, code, tmp_path):
    source = tmp_path / "drawing.json"
    original = BASE.read_bytes()
    source.write_bytes(original)
    ops = tmp_path / "op.json"
    ops.write_text(json.dumps(case["operations"]))
    with pytest.raises(InvalidDrawing) as err:
        generate(source, REQ, tmp_path / "bad", ops)
    assert code in {i.code for i in err.value.issues}
    assert source.read_bytes() == original and not (tmp_path / "bad").exists()


@pytest.mark.parametrize("section,index,key,value,code", [
    ("doors", 0, "offset_mm", 2000, "opening_overlap"),
    ("walls", 0, "end", [100, 100], "wall_axis"),
    ("walls", 0, "end", [11000, 101], "wall_axis"),
    ("rooms", 1, "min", [200, 5200], "room_overlap"),
    ("rooms", 0, "max", [11800, 5500], "room_wall"),
    ("blocks", 6, "block_id", "table_4", "seat_count"),
    ("blocks", 0, "block_id", "unlisted", "unknown_block"),
    ("blocks", 0, "id", "wall_s", "duplicate_id"),
    ("dimensions", 0, "end", [0, 0], "dimension_points"),
])
def test_final_invariants(section, index, key, value, code):
    raw = json.loads(BASE.read_bytes())
    raw[section][index][key] = value
    with pytest.raises(InvalidDrawing) as err:
        checked(raw)
    assert code in {i.code for i in err.value.issues}


def test_wrong_dimensions():
    raw = json.loads(BASE.read_bytes())
    raw["boundary"]["width_mm"] += 1
    with pytest.raises(InvalidDrawing, match="footprint_size"):
        checked(raw)


def test_parallel_wall_overlap_is_not_an_intentional_joint():
    raw = json.loads(BASE.read_bytes())
    raw["walls"].append(dict(id="near_s", start=[1000, 110], end=[1800, 110], thickness_mm=100))
    with pytest.raises(InvalidDrawing, match="wall_overlap"):
        checked(raw)


def test_reversed_vertical_host_and_rotated_swing():
    raw = json.loads(BASE.read_bytes())
    raw["doors"][0].update(wall_id="wall_w", offset_mm=1000, swing="right_out")
    document = generator.build(checked(raw), catalog())
    arc = document.modelspace().query('ARC[layer=="A-DOOR"]')[0]
    assert tuple(arc.dxf.center)[:2] == (100, 6900)
    assert (arc.dxf.end_angle - arc.dxf.start_angle) % 360 == 90
    leaf = document.modelspace().query('LINE[layer=="A-DOOR"]')[0]
    assert tuple(leaf.dxf.end)[:2] == (-900, 6900)


def test_rotation_changes_effective_bounds():
    raw = json.loads(BASE.read_bytes())
    raw["blocks"][-1].update(position=[11000, 8150], rotation_deg=90)
    with pytest.raises(InvalidDrawing, match="block_room"):
        checked(raw)
    raw["blocks"][-1]["position"][1] = 7800
    checked(raw)


def test_batch_validated_as_whole():
    base = checked(json.loads(BASE.read_bytes()))
    ops = [{"action": "delete", "entity_type": "wall", "id": "wall_s"}]
    changed = base.walls[0].model_copy(update={"id": "wall_s_new"})
    ops.append({"action": "create", "entity_type": "wall", "entity": changed.model_dump()})
    for opening, kind in [(base.doors[0], "door"), (base.windows[0], "window")]:
        ops.append({"action": "update", "entity_type": kind,
                    "entity": opening.model_dump() | {"wall_id": changed.id}})
    def apply(operations):
        result = working_copy(base, Batch.model_validate_json(json.dumps({"operations": operations})))
        return checked(result.model_dump(mode="json", exclude_none=True))
    with pytest.raises(InvalidDrawing, match="opening_host"):
        apply(ops[:2])
    assert apply(ops).doors[0].wall_id == changed.id
    with pytest.raises(ValueError, match="duplicate or reused"):
        apply(ops + [dict(ops[1], entity=base.walls[0].model_dump())])
    assert base.walls[0].id == "wall_s"


def test_offline_exports_and_edit(tmp_path, monkeypatch):
    def no_network(*args):
        pytest.fail("Engine attempted a network connection")
    monkeypatch.setattr(socket.socket, "connect", no_network)
    original, edited, repeat = (tmp_path / n for n in ("original", "edited", "repeat"))
    generate(BASE, REQ, original)
    before = {p.name: p.read_bytes() for p in original.iterdir()}
    generate(original / "drawing.json", original / "requirements.json", edited, MOVE)
    generate(BASE, REQ, repeat)
    assert before == {p.name: p.read_bytes() for p in original.iterdir()}
    expected = json.loads(BASE.read_bytes())
    expected["doors"][0]["offset_mm"] = 4000
    assert json.loads((edited / "drawing.json").read_bytes()) == expected

    for folder, hinge_x in [(original, 5100), (edited, 4100)]:
        doc = ezdxf.readfile(folder / "drawing.dxf")
        assert doc.units == 4 and not doc.audit().has_errors
        space = doc.modelspace()
        assert sorted(e.get_measurement() for e in space.query("DIMENSION")) == [9000, 12000]
        assert len(space.query('INSERT[layer=="A-FURN"]')) == 6
        assert len(space.query('INSERT[layer=="A-EQPM"]')) == 2
        assert len(space.query('LINE[layer=="A-GLAZ"]')) == 2
        assert set(generator.LAYERS) <= {e.dxf.layer for e in space}
        assert any(generator.NOTE in e.dxf.text for e in space.query("TEXT"))
        door = next(e for e in space.query("ARC") if e.dxf.radius == 1000)
        assert tuple(door.dxf.center)[:2] == (hinge_x, 100)
        assert (door.dxf.start_angle, door.dxf.end_angle) == (0, 90)
        outlines = []
        for wall in space.query('LWPOLYLINE[layer=="A-WALL"]'):
            pts = wall.get_points("xy")
            outlines.append(LineString(pts + pts[:1]))
        for x, gap in ((hinge_x - 100, False), (hinge_x + 500, True), (hinge_x + 1100, False)):
            assert any(line.covers(Point(x, 0)) for line in outlines) != gap
        assert ElementTree.parse(folder / "preview.svg").find(".//{*}path") is not None
    def raster(folder):
        with pymupdf.open(folder / "drawing.pdf") as pdf:
            assert len(pdf) == 1 and len(pdf[0].get_drawings()) > 20
            return pdf[0].get_pixmap().samples
    assert raster(original) == raster(repeat) != raster(edited)
    assert before["preview.svg"] == (repeat / "preview.svg").read_bytes()
    assert before["preview.svg"] != (edited / "preview.svg").read_bytes()
    with pytest.raises(FileExistsError):
        generate(BASE, REQ, original, MOVE)


def test_failed_export_never_publishes(tmp_path, monkeypatch):
    def failed(drawing, symbols, bundle):
        (bundle / "drawing.dxf").write_bytes(b"partial")
        raise ValueError("simulated render failure")
    monkeypatch.setattr(artifacts, "export", failed)
    with pytest.raises(ValueError, match="render failure"):
        generate(BASE, REQ, tmp_path / "failed")
    assert not list(tmp_path.iterdir())
