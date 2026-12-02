from typing import Annotated, Literal

from pydantic import Field

from .entities import Annotation, Block, Boundary, Dimension, Door, Id, Label, Model, Room, Wall, Window


class Drawing(Model):
    schema_version: Literal["1.0"]
    units: Literal["mm"]
    boundary: Boundary
    walls: list[Wall] = Field(max_length=500)
    rooms: list[Room] = Field(max_length=500)
    doors: list[Door] = Field(max_length=500)
    windows: list[Window] = Field(max_length=500)
    blocks: list[Block] = Field(max_length=500)
    annotations: list[Annotation] = Field(max_length=500)
    dimensions: list[Dimension] = Field(max_length=500)


class Requirements(Boundary):
    required_room_names: list[Label]
    seat_count: Annotated[int, Field(ge=0)] | None = None
    required_block_ids: list[Id]
    required_door_ids: list[Id]
    note: str
