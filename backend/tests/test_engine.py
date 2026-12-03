import json
import re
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
from app.cad.selection import model_outlines, selection_map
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
    parsed = checked(drawing)
    assert parsed.custom_fixtures == []
    ops = schema("operations")
    for batch in [json.loads(MOVE.read_bytes()), *(c["operations"] for c in CASES)]:
        ops.validate(batch)
        Batch.model_validate_json(json.dumps(batch))


def test_custom_fixture_contract_is_additive_and_supports_atomic_crud():
    raw = json.loads(BASE.read_bytes())
    raw["custom_fixtures"] = [{
        "id": "custom_counter",
        "name": "Custom counter",
        "category": "equipment",
        "width_mm": 1800,
        "depth_mm": 650,
        "position": [3500, 2500],
        "rotation_deg": 90,
        "room_id": "room_dining",
    }]
    schema("drawing").validate(raw)
    drawing = Drawing.model_validate_json(json.dumps(raw))
    assert drawing.custom_fixtures[0].depth_mm == 650

    fixture = raw["custom_fixtures"][0]
    batches = [
        {"operations": [{"action": "create", "entity_type": "custom_fixture", "entity": fixture}]},
        {"operations": [{"action": "update", "entity_type": "custom_fixture", "entity": fixture | {"width_mm": 2000}}]},
        {"operations": [{"action": "delete", "entity_type": "custom_fixture", "id": fixture["id"]}]},
    ]
    for batch in batches:
        schema("operations").validate(batch)
        parsed = Batch.model_validate_json(json.dumps(batch))
        operation = batch["operations"][0]
        base = drawing if operation["action"] != "create" else Drawing.model_validate_json(BASE.read_bytes())
        changed = working_copy(base, parsed)
        if operation["action"] == "delete":
            assert not changed.custom_fixtures
        else:
            assert changed.custom_fixtures
            if operation["action"] == "update":
                assert changed.custom_fixtures[0].width_mm == 2000


def test_circular_custom_fixture_contract_and_dxf_export(tmp_path):
    raw = json.loads(BASE.read_bytes())
    fixture = {
        "id": "round_table", "name": "Round table", "category": "furniture",
        "width_mm": 900, "depth_mm": 900, "position": [7000, 7500],
        "rotation_deg": 0, "room_id": "room_kitchen", "shape": "circle",
    }
    raw["custom_fixtures"] = [fixture]
    schema("drawing").validate(raw)
    drawing = checked(raw)
    assert drawing.custom_fixtures[0].shape == "circle"

    oval = json.loads(json.dumps(raw))
    oval["custom_fixtures"][0]["depth_mm"] = 600
    with pytest.raises(ValidationError, match="diameter"):
        Drawing.model_validate_json(json.dumps(oval))
    bad_shape = json.loads(json.dumps(raw))
    bad_shape["custom_fixtures"][0]["shape"] = "triangle"
    assert not schema("drawing").is_valid(bad_shape)

    exporter.export(drawing, catalog(), tmp_path)
    doc = ezdxf.readfile(tmp_path / "drawing.dxf")
    circles = list(doc.blocks.get("DF_CUSTOM_FIXTURE_001").query("CIRCLE"))
    assert len(circles) == 1 and circles[0].dxf.radius == 450
    assert not doc.audit().errors
    outline = next(e for e in model_outlines(drawing, catalog()) if e["id"] == "round_table")["outline"]
    assert len(outline) == 32
    assert all(abs(((x - 7000) ** 2 + (y - 7500) ** 2) ** 0.5 - 450) < 1e-6 for x, y in outline)


def test_catalog_exports_general_building_fixtures():
    symbols = catalog()
    generic_ids = {
        "bed_single", "bed_double", "sofa_2", "desk", "chair",
        "wardrobe", "toilet", "sink", "column_square", "column_round",
    }
    assert generic_ids <= symbols.keys()
    assert (symbols["column_square"].width_mm, symbols["column_square"].height_mm) == (300, 300)
    assert (symbols["column_round"].width_mm, symbols["column_round"].height_mm) == (300, 300)

    doc = generator.build(Drawing.model_validate_json(BASE.read_bytes()), symbols)
    for symbol_id in generic_ids - {"column_round"}:
        assert len(list(doc.blocks.get(symbol_id))) >= 2
    assert len(list(doc.blocks.get("column_round").query("CIRCLE"))) == 1
    assert not doc.audit().errors


def test_straight_stair_is_a_validated_catalog_block_with_treads_and_direction(tmp_path):
    symbols = catalog()
    stair = symbols["stair_straight"]
    assert (stair.width_mm, stair.height_mm) == (1000, 4400)
    assert "not a code-checked stair" in stair.description

    raw = json.loads(BASE.read_bytes())
    raw["blocks"].append({
        "id": "stair_1", "block_id": "stair_straight",
        "position": [10000, 3000], "rotation_deg": 0, "room_id": "room_dining",
    })
    drawing = checked(raw)
    exporter.export(drawing, symbols, tmp_path)

    doc = ezdxf.readfile(tmp_path / "drawing.dxf")
    stair_symbol = doc.blocks.get("stair_straight")
    assert len(list(stair_symbol.query("LWPOLYLINE"))) == 1
    assert len(list(stair_symbol.query("LINE"))) == 14
    assert [entity.dxf.text for entity in stair_symbol.query("TEXT")] == ["UP"]
    assert any(entity.dxf.name == "stair_straight" for entity in doc.modelspace().query("INSERT"))
    assert not doc.audit().errors
    assert (tmp_path / "preview.svg").is_file()
    assert (tmp_path / "drawing.pdf").is_file()


def test_orthogonal_l_room_validates_and_exports_its_outline(tmp_path):
    raw = json.loads(BASE.read_bytes())
    outline = [[200, 200], [11800, 200], [11800, 3000], [9000, 3000],
               [9000, 5400], [200, 5400]]
    raw["rooms"][0]["outline"] = outline
    schema("drawing").validate(raw)
    drawing = checked(raw)
    assert drawing.rooms[0].outline == [tuple(point) for point in outline]

    exporter.export(drawing, catalog(), tmp_path)
    doc = ezdxf.readfile(tmp_path / "drawing.dxf")
    room_lines = list(doc.modelspace().query('LWPOLYLINE[layer=="A-ROOM"]'))
    assert sorted(len(entity.get_points("xy")) for entity in room_lines) == [4, 6]
    assert doc.layers.get("A-ROOM").dxf.linetype == "DASHED"
    selected = selection_map(drawing, catalog(), tmp_path / "drawing.dxf")
    room = next(entity for entity in selected["entities"] if entity["id"] == "room_dining")
    assert len(room["outline"]) == 6

    operation = {"operations": [{
        "action": "update", "entity_type": "room", "entity": raw["rooms"][0],
    }]}
    schema("operations").validate(operation)
    Batch.model_validate_json(json.dumps(operation))


def test_room_outline_rejects_nonorthogonal_and_self_intersecting_shapes():
    raw = json.loads(BASE.read_bytes())
    raw["rooms"][0]["outline"] = [[200, 200], [11800, 200], [11800, 3000],
                                  [9000, 2500], [9000, 5400], [200, 5400]]
    with pytest.raises(ValidationError, match="axis-aligned"):
        Drawing.model_validate_json(json.dumps(raw))

    raw["rooms"][0]["outline"] = [
        [200, 200], [11800, 200], [11800, 5400], [200, 5400], [200, 3000],
        [9000, 3000], [9000, 4400], [4000, 4400], [4000, 1200], [11800, 1200],
        [200, 1200],
    ]
    drawing = Drawing.model_validate_json(json.dumps(raw))
    with pytest.raises(InvalidDrawing) as err:
        validate(drawing, Requirements.model_validate_json(REQ.read_bytes()), catalog())
    assert "room_outline" in {issue.code for issue in err.value.issues}


def test_room_hatch_and_wall_line_styles_export_as_editable_dxf(tmp_path):
    raw = json.loads(BASE.read_bytes())
    raw["rooms"][0]["hatch"] = "diagonal"
    raw["rooms"][0]["line_style"] = "continuous"
    raw["walls"][0]["line_style"] = "dashed"
    schema("drawing").validate(raw)
    exporter.export(checked(raw), catalog(), tmp_path)

    doc = ezdxf.readfile(tmp_path / "drawing.dxf")
    room_lines = list(doc.modelspace().query('LWPOLYLINE[layer=="A-ROOM"]'))
    wall_lines = list(doc.modelspace().query('LWPOLYLINE[layer=="A-WALL"]'))
    assert any(entity.dxf.linetype == "CONTINUOUS" for entity in room_lines)
    assert any(entity.dxf.linetype == "DASHED" for entity in wall_lines)
    assert len(list(doc.modelspace().query('HATCH[layer=="A-ROOM"]'))) == 1
    assert not doc.audit().errors


def test_validator_flags_near_miss_partition_junctions():
    raw = json.loads(BASE.read_bytes())
    raw["walls"].append({
        "id": "wall_near_miss", "start": [2000, 1000], "end": [2000, 5300],
        "thickness_mm": 200,
    })
    drawing = Drawing.model_validate_json(json.dumps(raw))
    with pytest.raises(InvalidDrawing) as err:
        validate(drawing, Requirements.model_validate_json(REQ.read_bytes()), catalog())
    assert "wall_junction" in {issue.code for issue in err.value.issues}


@pytest.mark.parametrize("section,key,value", [
    ("blocks", "rotation_deg", False), ("blocks", "rotation_deg", 45),
    ("blocks", "room_id", None), ("rooms", "extra", 1), ("walls", "start", [1]),
    ("walls", "line_style", "dotted"), ("rooms", "hatch", "crosshatch"),
    ("rooms", "outline", None),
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


def test_optional_checks_follow_the_plan_rules():
    raw = json.loads(BASE.read_bytes())
    raw["walls"].append({"id": "wall_bar", "start": [6000, 200], "end": [6000, 3000], "thickness_mm": 100})
    drawing = Drawing.model_validate_json(json.dumps(raw))
    rules = json.loads(REQ.read_bytes())
    validate(drawing, Requirements.model_validate(rules), catalog())  # walls may cross rooms by default

    strict = Requirements.model_validate({**rules, "checks": {"rooms_clear_of_walls": True}})
    with pytest.raises(InvalidDrawing) as err:
        validate(drawing, strict, catalog())
    assert {i.code for i in err.value.issues} == {"room_wall"}

    raw = json.loads(BASE.read_bytes())
    raw["blocks"][1]["position"] = raw["blocks"][0]["position"]
    stacked = Drawing.model_validate_json(json.dumps(raw))
    with pytest.raises(InvalidDrawing) as err:
        validate(stacked, Requirements.model_validate(rules), catalog())
    assert "block_overlap" in {i.code for i in err.value.issues}
    relaxed = Requirements.model_validate({**rules, "checks": {"fixtures_clear_of_each_other": False}})
    validate(stacked, relaxed, catalog())


def test_custom_fixture_bounds_room_and_overlap_validation(tmp_path):
    raw = json.loads(BASE.read_bytes())
    raw["custom_fixtures"] = [{
        "id": "custom_counter",
        "name": "Custom counter",
        "category": "equipment",
        "width_mm": 1800,
        "depth_mm": 650,
        "position": [7000, 7500],
        "rotation_deg": 90,
        "room_id": "room_kitchen",
    }]
    drawing = checked(raw)
    fixture = drawing.custom_fixtures[0]
    assert fixture.width_mm == 1800 and fixture.depth_mm == 650

    entities = model_outlines(drawing, catalog())
    outline = next(item for item in entities if item["id"] == "custom_counter")
    assert outline == {
        "id": "custom_counter", "kind": "custom_fixture", "label": "Custom counter",
        "outline": [(6675.0, 6600.0), (7325.0, 6600.0),
                    (7325.0, 8400.0), (6675.0, 8400.0)],
    }

    exporter.export(drawing, catalog(), tmp_path)
    doc = ezdxf.readfile(tmp_path / "drawing.dxf")
    custom_insert = doc.modelspace().query('INSERT[layer=="A-EQPM"]')[-1]
    assert custom_insert.dxf.name == "DF_CUSTOM_FIXTURE_001"
    assert len(list(doc.blocks.get(custom_insert.dxf.name).query("LWPOLYLINE"))) == 1
    assert not doc.audit().errors
    assert (tmp_path / "preview.svg").is_file()
    assert (tmp_path / "drawing.pdf").is_file()
    selected = selection_map(drawing, catalog(), tmp_path / "drawing.dxf")
    assert any(entity["id"] == "custom_counter" for entity in selected["entities"])
    selected_by_id = {entity["id"]: entity for entity in selected["entities"]}
    assert selected_by_id["label_dining"]["kind"] == "annotation"
    assert selected_by_id["dim_width"]["kind"] == "dimension"
    assert len(selected_by_id["label_dining"]["outline"]) == 4
    assert len(selected_by_id["dim_width"]["outline"]) == 4

    for position, room_id, code in (
        ([11750, 7500], "room_kitchen", "custom_fixture_bounds"),
        ([5000, 1800], "room_dining", "custom_fixture_overlap"),
        ([7000, 7500], "missing_room", "custom_fixture_room"),
    ):
        invalid = json.loads(json.dumps(raw))
        invalid["custom_fixtures"][0]["position"] = position
        invalid["custom_fixtures"][0]["room_id"] = room_id
        with pytest.raises(InvalidDrawing) as err:
            checked(invalid)
        assert code in {issue.code for issue in err.value.issues}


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


def test_fixture_overshoot_states_a_position_that_fits():
    raw = json.loads(BASE.read_bytes())
    raw["blocks"][-1].update(position=[11000, 8150], rotation_deg=90)
    with pytest.raises(InvalidDrawing) as caught:
        checked(raw)
    hint = next(i.message for i in caught.value.issues if i.code == "block_room")
    position = re.search(r"set position to \[([-\d.]+), ([-\d.]+)\]", hint)
    raw["blocks"][-1]["position"] = [float(position[1]), float(position[2])]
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
    expected["custom_fixtures"] = []
    expected["doors"][0]["offset_mm"] = 4000
    for wall in expected["walls"]:
        wall["line_style"] = "continuous"
    for room in expected["rooms"]:
        room["line_style"] = "dashed"
        room["hatch"] = "none"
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
