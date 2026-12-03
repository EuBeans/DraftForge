from typing import Annotated, Literal

from pydantic import Field

from .entities import (
    Annotation, Block, Boundary, CustomFixture, Dimension, Door, Id, Label, Model, Room, Wall, Window,
)


class Drawing(Model):
    schema_version: Literal["1.0"]
    units: Literal["mm"]
    boundary: Boundary
    walls: list[Wall] = Field(max_length=500)
    rooms: list[Room] = Field(max_length=500)
    doors: list[Door] = Field(max_length=500)
    windows: list[Window] = Field(max_length=500)
    blocks: list[Block] = Field(max_length=500)
    custom_fixtures: list[CustomFixture] = Field(default_factory=list, max_length=500)
    annotations: list[Annotation] = Field(max_length=500)
    dimensions: list[Dimension] = Field(max_length=500)


class Checks(Model):
    """Optional geometry checks a project can switch off; structural invariants always run."""

    rooms_clear_of_walls: bool = False
    rooms_clear_of_each_other: bool = True
    fixtures_inside_rooms: bool = True
    fixtures_clear_of_walls: bool = True
    fixtures_clear_of_each_other: bool = True


class Requirements(Boundary):
    required_room_names: list[Label]
    seat_count: Annotated[int, Field(ge=0)] | None = None
    required_block_ids: list[Id]
    required_door_ids: list[Id]
    note: str
    checks: Checks = Field(default_factory=Checks)


def with_footprint(drawing: Drawing, requirements: Requirements) -> Drawing:
    """The boundary always equals the locked footprint; changing the rules resizes it."""
    return drawing.model_copy(update={"boundary": Boundary(
        width_mm=requirements.width_mm, height_mm=requirements.height_mm)})


_CHECK_LABELS = {
    "rooms_clear_of_walls": ("walls may cross rooms", "rooms must stay clear of walls"),
    "rooms_clear_of_each_other": ("rooms may overlap", "rooms may not overlap"),
    "fixtures_inside_rooms": ("fixtures may leave their room", "fixtures stay inside their room"),
    "fixtures_clear_of_walls": ("fixtures may touch walls", "fixtures stay clear of walls"),
    "fixtures_clear_of_each_other": ("fixtures may overlap", "fixtures may not overlap"),
}


def describe_rule_changes(old: Requirements, new: Requirements, limit: int | None = 3) -> str:
    changes = []
    if (old.width_mm, old.height_mm) != (new.width_mm, new.height_mm):
        changes.append(f"footprint {new.width_mm:g} × {new.height_mm:g} mm")
    if old.seat_count != new.seat_count:
        changes.append("no seat target" if new.seat_count is None else f"{new.seat_count} seats")
    for field, noun in (("required_room_names", "room"), ("required_block_ids", "fixture"),
                        ("required_door_ids", "door")):
        before, after = set(getattr(old, field)), set(getattr(new, field))
        changes += [f"requires {noun} {item.replace('_', ' ')}" for item in sorted(after - before)]
        changes += [f"{noun} {item.replace('_', ' ')} optional" for item in sorted(before - after)]
    for field, (off, on) in _CHECK_LABELS.items():
        if getattr(old.checks, field) != getattr(new.checks, field):
            changes.append(on if getattr(new.checks, field) else off)
    if old.note != new.note:
        changes.append("note")
    if limit is None or len(changes) <= limit:
        return ", ".join(changes)
    return ", ".join(changes[:limit]) + f" (+{len(changes) - limit} more)"
