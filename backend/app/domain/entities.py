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
    line_style: Literal["continuous", "dashed"] = "continuous"


class Room(Entity):
    name: Label
    min: Point
    max: Point
    outline: list[Point] | None = Field(default=None, min_length=4, max_length=100)
    line_style: Literal["continuous", "dashed"] = "dashed"
    hatch: Literal["none", "solid", "diagonal"] = "none"

    @model_validator(mode="after")
    def validate_outline(self) -> Self:
        if self.outline is None:
            if "outline" in self.model_fields_set:
                raise ValueError("omit outline when the room is rectangular")
            return self
        if self.outline[0] == self.outline[-1]:
            raise ValueError("omit the repeated closing point from outline")
        for start, end in zip(self.outline, [*self.outline[1:], self.outline[0]]):
            if start == end or (start[0] != end[0] and start[1] != end[1]):
                raise ValueError("room outline edges must be nonzero and axis-aligned")
        bounds = (
            min(point[0] for point in self.outline), min(point[1] for point in self.outline),
            max(point[0] for point in self.outline), max(point[1] for point in self.outline),
        )
        if bounds != (*self.min, *self.max):
            raise ValueError("room min and max must match the outline bounds")
        return self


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


class CustomFixture(Entity):
    name: Label
    category: Literal["furniture", "equipment"]
    width_mm: Size
    depth_mm: Size
    position: Point
    rotation_deg: Literal[0, 90, 180, 270]
    room_id: Id | None = None
    shape: Literal["rectangle", "circle"] = "rectangle"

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
        if self.shape == "circle" and abs(self.width_mm - self.depth_mm) > 0.1:
            raise ValueError("a circular fixture needs width_mm equal to depth_mm (its diameter)")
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


Kind = Literal["wall", "room", "door", "window", "block", "custom_fixture", "annotation", "dimension"]
TYPES = dict(wall=Wall, room=Room, door=Door, window=Window, block=Block,
             custom_fixture=CustomFixture, annotation=Annotation, dimension=Dimension)


