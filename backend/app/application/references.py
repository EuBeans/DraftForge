"""Compose user-selected drawing entities into plain prompt context."""

from ..domain.drawing import Drawing
from .errors import ApplicationError

REFERENCE_HEADER = "Referenced drawing entities (selected by the user on the preview):"


def _fmt(value: float) -> str:
    return f"{value:g}"


def _describe(d: Drawing, entity_id: str) -> str | None:
    for room in d.rooms:
        if room.id == entity_id:
            return (f"- room {room.id} \"{room.name}\": min ({_fmt(room.min[0])}, "
                    f"{_fmt(room.min[1])}) mm, max ({_fmt(room.max[0])}, {_fmt(room.max[1])}) mm")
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
