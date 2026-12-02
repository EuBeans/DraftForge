import json
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from .drawing import Drawing
from .entities import Annotation, Block, Dimension, Door, Id, Kind, Model, Room, TYPES, Wall, Window


class Put(Model):
    action: Literal["create", "update"]
    entity_type: Kind
    entity: Wall | Room | Door | Window | Block | Annotation | Dimension

    @model_validator(mode="after")
    def check_kind(self) -> Self:
        if type(self.entity) is not TYPES[self.entity_type]:
            raise ValueError("entity does not match entity_type")
        return self


class Delete(Model):
    action: Literal["delete"]
    entity_type: Kind
    id: Id


class Batch(Model):
    operations: list[Annotated[Put | Delete, Field(discriminator="action")]] = Field(
        min_length=1, max_length=100
    )


def working_copy(base: Drawing, batch: Batch) -> Drawing:
    data = base.model_dump(mode="json", exclude_none=True)
    used = {e["id"] for kind in TYPES for e in data[kind + "s"]}
    for op in batch.operations:
        entities = data[op.entity_type + "s"]
        key = op.id if isinstance(op, Delete) else op.entity.id
        i = next((i for i, e in enumerate(entities) if e["id"] == key), None)
        if op.action == "create":
            if key in used:
                raise ValueError(f"duplicate or reused entity ID: {key}")
            used.add(key)
            entities.append(op.entity.model_dump(exclude_none=True))
        elif i is None:
            raise ValueError(f"unknown {op.entity_type}: {key}")
        elif isinstance(op, Delete):
            del entities[i]
        else:
            entities[i] = op.entity.model_dump(exclude_none=True)
    return Drawing.model_validate_json(json.dumps(data))
