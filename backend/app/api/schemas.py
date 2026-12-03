import json
from typing import Literal
from uuid import UUID

from pydantic import ConfigDict, Field, ValidationError, field_validator, model_validator

from ..agent.orchestrator import InferencePolicy
from ..domain.drawing import Drawing, Requirements
from ..domain.entities import Id, Model
from ..domain.operations import Batch
from ..geometry.layout import RoomRequest


class RequestModel(Model):
    model_config = ConfigDict(extra="forbid")


class ProjectCreate(RequestModel):
    name: str = Field(min_length=1, max_length=120)
    inference_policy: InferencePolicy = InferencePolicy.LOCAL_ONLY
    drawing: Drawing
    requirements: Requirements

    @field_validator("inference_policy", mode="before")
    @classmethod
    def parse_policy(cls, value):
        if isinstance(value, str):
            try:
                return InferencePolicy(value)
            except ValueError as exc:
                raise ValueError("inference_policy must be LOCAL_ONLY or CLOUD_ALLOWED") from exc
        return value

    @field_validator("drawing", mode="before")
    @classmethod
    def parse_drawing_json(cls, value):
        if isinstance(value, dict):
            try:
                return Drawing.model_validate_json(json.dumps(value))
            except ValidationError as exc:
                raise ValueError("drawing does not match the canonical contract") from exc
        return value

    @field_validator("requirements", mode="before")
    @classmethod
    def parse_requirements_json(cls, value):
        if isinstance(value, dict):
            try:
                return Requirements.model_validate_json(json.dumps(value))
            except ValidationError as exc:
                raise ValueError("requirements do not match the canonical contract") from exc
        return value

    @field_validator("name")
    @classmethod
    def nonblank_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value


class PlanDraftCreate(RequestModel):
    name: str = Field(min_length=1, max_length=120)
    brief: str = Field(min_length=1, max_length=4000)
    inference_policy: InferencePolicy = InferencePolicy.LOCAL_ONLY
    provider_id: Literal["ollama", "vllm", "anthropic", "openai"]

    @field_validator("name", "brief")
    @classmethod
    def nonblank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("value must not be blank")
        return value

    @field_validator("inference_policy", mode="before")
    @classmethod
    def parse_policy(cls, value):
        if isinstance(value, str):
            try:
                return InferencePolicy(value)
            except ValueError as exc:
                raise ValueError("inference_policy must be LOCAL_ONLY or CLOUD_ALLOWED") from exc
        return value


class PlanDraftAnswer(RequestModel):
    answer: str = Field(min_length=1, max_length=4000)

    @field_validator("answer")
    @classmethod
    def nonblank_answer(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("answer must not be blank")
        return value


class ManualEditRequest(RequestModel):
    base_revision_id: str
    batch: Batch | None = None
    requirements: Requirements | None = Field(
        default=None, description="Full replacement plan rules; width_mm/height_mm also resize the boundary.")

    @field_validator("base_revision_id")
    @classmethod
    def valid_base_revision(cls, value: str) -> str:
        return str(UUID(value))

    @model_validator(mode="after")
    def has_change(self) -> "ManualEditRequest":
        if self.batch is None and self.requirements is None:
            raise ValueError("provide a batch, requirements, or both")
        return self


class RoomPlanRequest(RequestModel):
    base_revision_id: str
    room: RoomRequest

    @field_validator("base_revision_id")
    @classmethod
    def valid_base_revision(cls, value: str) -> str:
        return str(UUID(value))


class PolicyUpdate(RequestModel):
    inference_policy: InferencePolicy

    @field_validator("inference_policy", mode="before")
    @classmethod
    def parse_policy(cls, value):
        if isinstance(value, str):
            try:
                return InferencePolicy(value)
            except ValueError as exc:
                raise ValueError("inference_policy must be LOCAL_ONLY or CLOUD_ALLOWED") from exc
        return value


class GenerateRequest(RequestModel):
    prompt: str = Field(min_length=1, max_length=4000)
    base_revision_id: str
    provider_id: Literal["ollama", "vllm", "anthropic", "openai"]
    references: list[Id] = Field(default_factory=list, max_length=12)

    @field_validator("base_revision_id")
    @classmethod
    def valid_base_revision(cls, value: str) -> str:
        return str(UUID(value))


class RestoreRequest(RequestModel):
    revision_id: str
    base_revision_id: str

    @field_validator("revision_id", "base_revision_id")
    @classmethod
    def valid_revision_ids(cls, value: str) -> str:
        return str(UUID(value))


class HistoryNavigateRequest(RequestModel):
    entry_id: str
    base_revision_id: str

    @field_validator("entry_id", "base_revision_id")
    @classmethod
    def valid_history_ids(cls, value: str) -> str:
        return str(UUID(value))


ExportFormat = Literal["dxf", "pdf"]
