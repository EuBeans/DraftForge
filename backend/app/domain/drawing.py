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
