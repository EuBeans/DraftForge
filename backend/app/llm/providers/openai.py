"""Cloud inference through the official OpenAI SDK (Responses API). Only constructed under CLOUD_ALLOWED."""

import json

import httpx2
import openai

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

OPENAI_ENDPOINT = "https://api.openai.com/v1"


def _rate_limit_message(error: openai.RateLimitError) -> str:
    body = error.body
    details = body.get("error", body) if isinstance(body, dict) else {}
    if not isinstance(details, dict):
        details = {}

    code = details.get("code") or error.code
    error_type = details.get("type") or error.type
    if not isinstance(code, str):
        code = None
    if not isinstance(error_type, str):
        error_type = None
    if code == "insufficient_quota" or error_type == "insufficient_quota":
        return "OpenAI API quota is exhausted. Check billing, usage, and project limits."
    if code == "billing_hard_limit_reached":
        return "OpenAI API billing limit was reached. Check the project's billing limits."

    limit_kind = {
        "requests": "request",
        "tokens": "token",
    }.get(error_type)
    if code == "rate_limit_exceeded" or limit_kind:
        detail = f"{limit_kind} " if limit_kind else "request or token "
        return (
            f"OpenAI {detail}rate limit reached. Wait before retrying or review the "
            "API project's rate limits."
        )
    return (
        "OpenAI rate limit reached after bounded retries. Check API usage and rate limits, "
        "then try again."
    )


class OpenAIProvider:
    provider_id = "openai"
    deployment_class = "cloud"
    capabilities = ModelCapabilities(tool_calling=True, structured_output=True)

    def __init__(self, config: ProviderConfig, api_key: str, *,
                 http_client: httpx2.AsyncClient | None = None):
        if config.provider != "openai" or config.deployment_class != "cloud":
            raise ValueError("OpenAI provider requires a cloud OpenAI configuration")
        if config.approved_endpoint.rstrip("/") != OPENAI_ENDPOINT:
            raise ValueError("OpenAI endpoint must be the official API endpoint")
        if not api_key:
            raise ValueError("OPENAI_API_KEY is required for the OpenAI provider")
        self._config = config
        # Explicit base_url stops the SDK from honouring OPENAI_BASE_URL.
        self._client = openai.AsyncOpenAI(
            api_key=api_key,
            base_url=OPENAI_ENDPOINT,
            timeout=httpx2.Timeout(config.request_timeout_seconds,
                                   connect=config.connect_timeout_seconds),
            max_retries=config.max_retries,
            http_client=http_client,
        )

    @property
    def model_id(self) -> str:
        return self._config.model

    @staticmethod
    def _native_items(message: Message) -> list[dict]:
        if message.role == "user":
            return [{"role": "user", "content": "\n".join(b.text for b in message.content)}]
        items: list[dict] = []
        for block in message.content:
            if isinstance(block, TextBlock):
                items.append({"role": "assistant", "content": block.text})
            elif isinstance(block, ToolCall):
                items.append({"type": "function_call", "call_id": block.id, "name": block.name,
                              "arguments": json.dumps(block.arguments, separators=(",", ":"))})
            elif isinstance(block, ToolResult):
                items.append({"type": "function_call_output", "call_id": block.call_id,
                              "output": json.dumps(block.payload, separators=(",", ":"))})
        return items

    def _parse(self, response) -> LLMResponse:
        content: list[TextBlock | ToolCall] = []
        refused = False
        for item in response.output:
            if item.type == "message":
                for part in item.content:
                    if part.type == "output_text" and part.text.strip():
                        content.append(TextBlock(text=part.text))
                    elif part.type == "refusal":
                        refused = True
                        content.append(TextBlock(text=part.refusal))
            elif item.type == "function_call":
                try:
                    arguments, error = json.loads(item.arguments), None
                except ValueError:
                    arguments, error = {}, "arguments are not valid JSON"
                if not isinstance(arguments, dict):
                    arguments, error = {}, "arguments must be a JSON object"
                content.append(ToolCall(id=item.call_id, name=item.name, arguments=arguments,
                                        arguments_error=error))
            # Reasoning and built-in tool items are intentionally not exposed or executed.
        texts = [b for b in content if isinstance(b, TextBlock)]
        if refused:
            finish, content = "refusal", texts
        elif response.status == "incomplete":
            reason = getattr(response.incomplete_details, "reason", None)
            finish, content = ("max_tokens" if reason == "max_output_tokens" else "refusal"), texts
        elif response.status != "completed":
            raise ProviderError(f"OpenAI response status: {response.status}")
        else:
            finish = "tool_calls" if len(texts) != len(content) else "stop"
        usage = response.usage
        return LLMResponse(
            content=content,
            finish_reason=finish,
            usage=Usage(input_tokens=getattr(usage, "input_tokens", None),
                        output_tokens=getattr(usage, "output_tokens", None)),
        )

    async def generate(self, request: LLMRequest) -> LLMResponse:
        try:
            response = await self._client.responses.create(
                model=self._config.model,
                instructions=request.system_prompt,
                input=[item for m in request.messages for item in self._native_items(m)],
                tools=[{"type": "function", "name": t.name, "description": t.description,
                        "parameters": t.input_schema, "strict": False} for t in request.tools],
                max_output_tokens=request.output_limit,
                store=False,
                **({"tool_choice": "required"} if request.tool_required and request.tools else {}),
            )
        except openai.RateLimitError as exc:
            raise ProviderError(_rate_limit_message(exc)) from None
        except openai.APITimeoutError:
            raise ProviderError("OpenAI request timed out") from None
        except openai.AuthenticationError:
            raise ProviderError("OpenAI rejected the configured credentials") from None
        except openai.APIStatusError as exc:
            raise ProviderError(f"OpenAI returned HTTP {exc.status_code}") from None
        except openai.APIConnectionError:
            raise ProviderError("OpenAI API is unreachable") from None
        except openai.OpenAIError as exc:
            raise ProviderError(f"OpenAI SDK error: {type(exc).__name__}") from None
        return self._parse(response)

    async def health_check(self) -> HealthStatus:
        try:
            await self._client.models.retrieve(self._config.model)
        except openai.NotFoundError:
            return HealthStatus(available=False, message="Configured OpenAI model ID was not found")
        except openai.OpenAIError as exc:
            return HealthStatus(available=False, message=f"OpenAI health check failed: {type(exc).__name__}")
        return HealthStatus(available=True, message=f"OpenAI model {self._config.model} is available")
