"""Compose user-selected drawing entities into plain prompt context."""

from ..domain.drawing import Drawing
from .errors import ApplicationError

REFERENCE_HEADER = "Referenced drawing entities (selected by the user on the preview):"


def _fmt(value: float) -> str:
    return f"{value:g}"


def _describe(d: Drawing, entity_id: str) -> str | None:
    for room in d.rooms:
        if room.id == entity_id:
            bounds = (f"min ({_fmt(room.min[0])}, {_fmt(room.min[1])}) mm, "
                      f"max ({_fmt(room.max[0])}, {_fmt(room.max[1])}) mm")
            outline = (f", orthogonal outline {room.outline} mm" if room.outline is not None else "")
            return f"- room {room.id} \"{room.name}\": {bounds}{outline}"
    for wall in d.walls:
        if wall.id == entity_id:
            return (f"- wall {wall.id}: start ({_fmt(wall.start[0])}, {_fmt(wall.start[1])}) mm, "
                    f"end ({_fmt(wall.end[0])}, {_fmt(wall.end[1])}) mm, "
                    f"thickness {_fmt(wall.thickness_mm)} mm")
    for door in d.doors:
        if door.id == entity_id:
            return (f"- door {door.id}: on wall {door.wall_id}, offset {_fmt(door.offset_mm)} mm, "
                    f"width {_fmt(door.width_mm)} mm, swing {door.swing}")
    for window in d.windows:
        if window.id == entity_id:
            return (f"- window {window.id}: on wall {window.wall_id}, offset "
                    f"{_fmt(window.offset_mm)} mm, width {_fmt(window.width_mm)} mm")
    for block in d.blocks:
        if block.id == entity_id:
            room = f", in room {block.room_id}" if block.room_id else ""
            return (f"- block {block.id} ({block.block_id}): position ({_fmt(block.position[0])}, "
                    f"{_fmt(block.position[1])}) mm, rotation {_fmt(block.rotation_deg)} deg{room}")
    for fixture in d.custom_fixtures:
        if fixture.id == entity_id:
            room = f", in room {fixture.room_id}" if fixture.room_id else ""
            size = (f"{_fmt(fixture.width_mm)} mm diameter circle" if fixture.shape == "circle"
                    else f"{_fmt(fixture.width_mm)} x {_fmt(fixture.depth_mm)} mm")
            return (f"- custom_fixture {fixture.id} \"{fixture.name}\": {size}, position "
                    f"({_fmt(fixture.position[0])}, {_fmt(fixture.position[1])}) mm, "
                    f"rotation {_fmt(fixture.rotation_deg)} deg{room}")
    for annotation in d.annotations:
        if annotation.id == entity_id:
            return (f"- annotation {annotation.id} \"{annotation.text}\": position "
                    f"({_fmt(annotation.position[0])}, {_fmt(annotation.position[1])}) mm")
    for dimension in d.dimensions:
        if dimension.id == entity_id:
            length = ((dimension.end[0] - dimension.start[0]) ** 2
                      + (dimension.end[1] - dimension.start[1]) ** 2) ** 0.5
            return (f"- dimension {dimension.id}: {_fmt(length)} mm from "
                    f"({_fmt(dimension.start[0])}, {_fmt(dimension.start[1])}) mm to "
                    f"({_fmt(dimension.end[0])}, {_fmt(dimension.end[1])}) mm")
    return None


def compose_prompt(prompt: str, d: Drawing, references: list[str]) -> str:
    if not references:
        return prompt
    lines, unknown = [], []
    for entity_id in dict.fromkeys(references):
        line = _describe(d, entity_id)
        (lines if line else unknown).append(line or entity_id)
    if unknown:
        raise ApplicationError(422, "unknown_reference",
                               f"Referenced entities are not in the base revision: {', '.join(unknown)}")
    return "\n".join([prompt.rstrip(), "", REFERENCE_HEADER, *lines])
