"""Cloud inference through the official Anthropic SDK. Only constructed under CLOUD_ALLOWED."""

import json

import anthropic
import httpx2

from ..base import (
    HealthStatus,
    LLMRequest,
    LLMResponse,
    Message,
    ModelCapabilities,
    ProviderConfig,
    ProviderError,
    TextBlock,
    ToolCall,
    ToolResult,
    Usage,
)

ANTHROPIC_ENDPOINT = "https://api.anthropic.com"

_FINISH = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "tool_use": "tool_calls",
    "max_tokens": "max_tokens",
    "model_context_window_exceeded": "max_tokens",
    "refusal": "refusal",
}


class AnthropicProvider:
    provider_id = "anthropic"
    deployment_class = "cloud"
    capabilities = ModelCapabilities(tool_calling=True, structured_output=True)

    def __init__(self, config: ProviderConfig, api_key: str, *,
                 http_client: httpx2.AsyncClient | None = None):
        if config.provider != "anthropic" or config.deployment_class != "cloud":
            raise ValueError("Anthropic provider requires a cloud Anthropic configuration")
        if config.approved_endpoint.rstrip("/") != ANTHROPIC_ENDPOINT:
            raise ValueError("Anthropic endpoint must be the official API endpoint")
        if not api_key:
            raise ValueError("ANTHROPIC_API_KEY is required for the Anthropic provider")
        self._config = config
        # Explicit key and base_url stop the SDK from consulting profiles, config files or
        # ANTHROPIC_BASE_URL; tracing is disabled so no spans carry prompt content.
        self._client = anthropic.AsyncAnthropic(
            api_key=api_key,
            base_url=ANTHROPIC_ENDPOINT,
            timeout=httpx2.Timeout(config.request_timeout_seconds,
                                   connect=config.connect_timeout_seconds),
            max_retries=config.max_retries,
            open_telemetry=False,
            http_client=http_client,
        )

    @property
    def model_id(self) -> str:
        return self._config.model

    @staticmethod
    def _native_message(message: Message) -> dict:
        if message.role == "tool":
            blocks = []
            for block in message.content:
                assert isinstance(block, ToolResult)
                blocks.append({"type": "tool_result", "tool_use_id": block.call_id,
                               "content": json.dumps(block.payload, separators=(",", ":")),
                               "is_error": block.is_error})
            return {"role": "user", "content": blocks}
        blocks = []
        for block in message.content:
            if isinstance(block, TextBlock):
                blocks.append({"type": "text", "text": block.text})
            elif isinstance(block, ToolCall):
                blocks.append({"type": "tool_use", "id": block.id, "name": block.name,
                               "input": block.arguments})
        return {"role": message.role, "content": blocks}

    def _parse(self, response) -> LLMResponse:
        content: list[TextBlock | ToolCall] = []
        for block in response.content:
            if block.type == "text":
                if block.text.strip():
                    content.append(TextBlock(text=block.text))
            elif block.type == "tool_use":
                if isinstance(block.input, dict):
                    content.append(ToolCall(id=block.id, name=block.name, arguments=block.input))
                else:
                    content.append(ToolCall(id=block.id, name=block.name, arguments={},
                                            arguments_error="arguments must be a JSON object"))
            # Reasoning blocks are intentionally not exposed.
        finish = _FINISH.get(response.stop_reason or "")
        if finish is None:
            raise ProviderError(f"Unsupported Anthropic stop reason: {response.stop_reason}")
        has_calls = any(isinstance(b, ToolCall) for b in content)
        if finish == "tool_calls" and not has_calls:
            raise ProviderError("Anthropic reported tool use without a tool call")
        if finish == "stop" and has_calls:
            finish = "tool_calls"
        if finish in ("max_tokens", "refusal"):
            content = [b for b in content if isinstance(b, TextBlock)]
        usage = response.usage
        return LLMResponse(
            content=content,
            finish_reason=finish,
            usage=Usage(input_tokens=getattr(usage, "input_tokens", None),
                        output_tokens=getattr(usage, "output_tokens", None)),
        )

    async def generate(self, request: LLMRequest) -> LLMResponse:
        try:
            response = await self._client.messages.create(
                model=self._config.model,
                max_tokens=request.output_limit,
                system=request.system_prompt,
                messages=[self._native_message(m) for m in request.messages],
                tools=[{"name": t.name, "description": t.description,
                        "input_schema": t.input_schema} for t in request.tools],
                **({"tool_choice": {"type": "any"}} if request.tool_required and request.tools else {}),
            )
        except anthropic.RateLimitError:
            raise ProviderError("Anthropic rate limit reached after bounded retries") from None
        except anthropic.APITimeoutError:
            raise ProviderError("Anthropic request timed out") from None
        except anthropic.AuthenticationError:
            raise ProviderError("Anthropic rejected the configured credentials") from None
        except anthropic.APIStatusError as exc:
            raise ProviderError(f"Anthropic returned HTTP {exc.status_code}") from None
        except anthropic.APIConnectionError:
            raise ProviderError("Anthropic API is unreachable") from None
        except anthropic.AnthropicError as exc:
            raise ProviderError(f"Anthropic SDK error: {type(exc).__name__}") from None
        return self._parse(response)

    async def health_check(self) -> HealthStatus:
        try:
            await self._client.models.retrieve(self._config.model)
        except anthropic.NotFoundError:
            return HealthStatus(available=False, message="Configured Claude model ID was not found")
        except anthropic.AnthropicError as exc:
            return HealthStatus(available=False, message=f"Anthropic health check failed: {type(exc).__name__}")
        return HealthStatus(available=True, message=f"Claude model {self._config.model} is available")
