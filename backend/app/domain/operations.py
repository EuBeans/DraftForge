import json
from typing import Annotated, Literal, Self

from pydantic import Field, ValidationError, model_validator

from .drawing import Drawing
from .entities import (
    Annotation, Block, CustomFixture, Dimension, Door, Id, Kind, Model, Room, TYPES, Wall, Window,
)


class Put(Model):
    action: Literal["create", "update"]
    entity_type: Kind
    entity: Wall | Room | Door | Window | Block | CustomFixture | Annotation | Dimension

    @model_validator(mode="before")
    @classmethod
    def parse_declared_kind(cls, data):
        # Validate against the declared type so errors name only that type's fields.
        if not isinstance(data, dict) or not isinstance(data.get("entity"), dict):
            return data
        model = TYPES.get(data.get("entity_type"))
        if model is None:
            return data
        try:
            entity = model.model_validate_json(json.dumps(data["entity"]))
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(str(part) for part in error['loc']) or 'entity'}: {error['msg']}"
                for error in exc.errors()
            )
            raise ValueError(f"invalid {data['entity_type']} entity: {problems}") from None
        return {**data, "entity": entity}

    @model_validator(mode="after")
    def check_kind(self) -> Self:
        if type(self.entity) is not TYPES[self.entity_type]:
            raise ValueError("entity does not match entity_type")
        return self


class Delete(Model):
    action: Literal["delete"]
    entity_type: Kind
    id: Id


Operation = Annotated[Put | Delete, Field(discriminator="action")]


class Batch(Model):
    operations: list[Operation] = Field(min_length=1, max_length=100)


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
