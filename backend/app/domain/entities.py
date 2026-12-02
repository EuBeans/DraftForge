"""Canonical millimetre geometry and atomic, full-replacement operations."""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Id = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")]
Size = Annotated[float, Field(gt=0, le=1_000_000)]
Coord = Annotated[float, Field(ge=-1_000_000, le=1_000_000)]
Point = tuple[Coord, Coord]
Label = Annotated[str, Field(min_length=1, max_length=120)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Boundary(Model):
    width_mm: Size
    height_mm: Size


class Entity(Model):
    id: Id


class Wall(Entity):
    start: Point
    end: Point
    thickness_mm: Size


class Room(Entity):
    name: Label
    min: Point
    max: Point


class Window(Entity):
    wall_id: Id
    offset_mm: Annotated[float, Field(ge=0, le=1_000_000)]
    width_mm: Size


class Door(Window):
    swing: Literal["left_in", "right_in", "left_out", "right_out"]


class Block(Entity):
    block_id: Id
    position: Point
    rotation_deg: Literal[0, 90, 180, 270]
    room_id: Id | None = None

    @field_validator("rotation_deg", mode="before")
    @classmethod
    def reject_boolean_rotation(cls, value):
        if isinstance(value, bool):
            raise ValueError("rotation must be numeric")
        return value

    @model_validator(mode="after")
    def reject_explicit_null(self) -> Self:
        if self.room_id is None and "room_id" in self.model_fields_set:
            raise ValueError("omit room_id when not assigned")
        return self


class Annotation(Entity):
    position: Point
    text: Label


class Dimension(Entity):
    start: Point
    end: Point
    offset_mm: Coord


class Symbol(Boundary):
    id: Id
    category: Literal["furniture", "equipment"]
    seat_count: Annotated[int, Field(ge=0)]
    description: str


class Catalog(Model):
    units: Literal["mm"]
    blocks: list[Symbol]


Kind = Literal["wall", "room", "door", "window", "block", "annotation", "dimension"]
TYPES = dict(wall=Wall, room=Room, door=Door, window=Window, block=Block,
             annotation=Annotation, dimension=Dimension)


