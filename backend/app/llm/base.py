from typing import Annotated, Literal, Protocol, Self

from pydantic import Field, model_validator

from ..domain.entities import Model


class TextBlock(Model):
    type: Literal["text"] = "text"
    text: str


class ToolCall(Model):
    type: Literal["tool_call"] = "tool_call"
    id: str
    name: str
    arguments: dict[str, object]
    # Set by adapters when native arguments were not a JSON object; the registry rejects the call.
    arguments_error: str | None = None


class ToolResult(Model):
    type: Literal["tool_result"] = "tool_result"
    call_id: str
    payload: dict[str, object]
    is_error: bool = False


ContentBlock = Annotated[TextBlock | ToolCall | ToolResult, Field(discriminator="type")]


class Message(Model):
    role: Literal["user", "assistant", "tool"]
    content: list[ContentBlock]

    @model_validator(mode="after")
    def content_matches_role(self) -> Self:
        expected = {
            "user": TextBlock,
            "assistant": (TextBlock, ToolCall),
            "tool": ToolResult,
        }[self.role]
        if not all(isinstance(block, expected) for block in self.content):
            raise ValueError(f"{self.role} message contains an invalid content block")
        return self


class ToolDefinition(Model):
    name: str
    description: str
    input_schema: dict[str, object]


class LLMRequest(Model):
    messages: list[Message]
    system_prompt: str
    tools: list[ToolDefinition]
    output_limit: int = Field(gt=0, le=8192)
    # Forces a tool call where the provider supports it; adapters without support ignore it.
    tool_required: bool = False


class ModelCapabilities(Model):
    tool_calling: bool
    structured_output: bool
    vision: bool = False
    context_window: int | None = None


class Usage(Model):
    input_tokens: int | None = None
    output_tokens: int | None = None


class LLMResponse(Model):
    content: list[TextBlock | ToolCall]
    finish_reason: Literal[
        "stop", "tool_calls", "max_tokens", "refusal", "needs_clarification", "unsupported"
    ]
    usage: Usage = Field(default_factory=Usage)
    continuation_metadata: dict[str, object] | None = None

    @model_validator(mode="after")
    def content_matches_finish(self) -> Self:
        has_call = any(isinstance(block, ToolCall) for block in self.content)
        if (self.finish_reason == "tool_calls") != has_call:
            raise ValueError("response tool calls must match finish_reason")
        return self


class HealthStatus(Model):
    available: bool
    message: str


class ProviderConfig(Model):
    """Trusted server-side configuration; never built from request payloads."""

    provider: Literal["ollama", "vllm", "anthropic", "openai"]
    model: str = Field(min_length=1, max_length=200)
    approved_endpoint: str
    deployment_class: Literal["local", "cloud"]
    request_timeout_seconds: float = Field(default=120, gt=0, le=900)
    connect_timeout_seconds: float = Field(default=5, gt=0, le=30)
    max_retries: int = Field(default=2, ge=0, le=3)
    # vLLM/Qwen only: thinking consumes the output budget, so it is opt-in.
    enable_thinking: bool = False


class LLMProvider(Protocol):
    @property
    def provider_id(self) -> str: ...

    @property
    def model_id(self) -> str: ...

    @property
    def deployment_class(self) -> Literal["local", "cloud"]: ...

    @property
    def capabilities(self) -> ModelCapabilities: ...

    async def generate(self, request: LLMRequest) -> LLMResponse: ...

    async def health_check(self) -> HealthStatus: ...


class ProviderError(RuntimeError):
    """Expected provider failure, reported without falling back to another provider."""
