"""Local inference through a loopback Ollama server using its native chat/tool API."""

import json
from ipaddress import ip_address
from urllib.parse import urlsplit

import httpx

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

_UNVERIFIED = ModelCapabilities(tool_calling=False, structured_output=False)


def require_loopback_endpoint(url: str, label: str = "Ollama") -> str:
    parts = urlsplit(url)
    if parts.scheme != "http" or parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError(f"{label} endpoint must be a plain http:// loopback URL")
    if parts.path not in ("", "/"):
        raise ValueError(f"{label} endpoint must not include a path (no proxies)")
    host = parts.hostname or ""
    if host != "localhost":
        try:
            if not ip_address(host).is_loopback:
                raise ValueError
        except ValueError:
            raise ValueError(f"{label} endpoint must be loopback in V0.1") from None
    return f"http://{parts.netloc}"


def _is_cloud_tag(model: str) -> bool:
    tag = model.rsplit(":", 1)[-1] if ":" in model else ""
    return tag == "cloud" or tag.endswith("-cloud") or model.endswith("-cloud")


class OllamaProvider:
    provider_id = "ollama"
    deployment_class = "local"

    def __init__(self, config: ProviderConfig, *, transport: httpx.AsyncBaseTransport | None = None):
        if config.provider != "ollama" or config.deployment_class != "local":
            raise ValueError("Ollama provider requires a local Ollama configuration")
        if _is_cloud_tag(config.model):
            raise ValueError("Cloud-hosted Ollama model tags are not permitted")
        self._config = config
        self._base_url = require_loopback_endpoint(config.approved_endpoint)
        self._transport = transport
        self._capabilities = _UNVERIFIED
        self._call_counter = 0

    @property
    def model_id(self) -> str:
        return self._config.model

    @property
    def capabilities(self) -> ModelCapabilities:
        return self._capabilities

    def _client(self) -> httpx.AsyncClient:
        timeout = httpx.Timeout(self._config.request_timeout_seconds,
                                connect=self._config.connect_timeout_seconds)
        # trust_env=False ignores proxy environment variables; redirects are never followed.
        return httpx.AsyncClient(base_url=self._base_url, timeout=timeout, trust_env=False,
                                 follow_redirects=False, transport=self._transport)

    async def _post(self, path: str, body: dict) -> dict:
        try:
            async with self._client() as client:
                response = await client.post(path, json=body)
        except httpx.TimeoutException:
            raise ProviderError("Ollama request timed out") from None
        except httpx.HTTPError as exc:
            raise ProviderError(f"Ollama is unavailable: {type(exc).__name__}") from None
        if response.status_code != 200:
            raise ProviderError(f"Ollama returned HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError:
            raise ProviderError("Ollama returned a non-JSON response") from None
        if not isinstance(payload, dict):
            raise ProviderError("Ollama returned an unexpected response shape")
        return payload

    async def health_check(self) -> HealthStatus:
        self._capabilities = _UNVERIFIED
        try:
            info = await self._post("/api/show", {"model": self._config.model})
        except ProviderError as exc:
            return HealthStatus(available=False, message=str(exc))
        if info.get("remote_host") or info.get("remote_model"):
            return HealthStatus(available=False, message="Model is served remotely; LOCAL_ONLY forbids it")
        capabilities = info.get("capabilities")
        if not isinstance(capabilities, list) or "tools" not in capabilities:
            return HealthStatus(available=False, message="Installed model does not advertise tool calling")
        context = None
        model_info = info.get("model_info")
        if isinstance(model_info, dict):
            lengths = [v for k, v in model_info.items()
                       if k.endswith(".context_length") and isinstance(v, int)]
            context = lengths[0] if lengths else None
        self._capabilities = ModelCapabilities(
            tool_calling=True, structured_output=True, vision="vision" in capabilities,
            context_window=context,
        )
        return HealthStatus(available=True, message=f"Local model {self._config.model} supports tools")

    def _serialize(self, request: LLMRequest) -> dict:
        names: dict[str, str] = {}
        messages: list[dict] = [{"role": "system", "content": request.system_prompt}]
        for message in request.messages:
            messages.extend(self._native_messages(message, names))
        return {
            "model": self._config.model,
            "messages": messages,
            "tools": [{"type": "function", "function": {
                "name": t.name, "description": t.description, "parameters": t.input_schema,
            }} for t in request.tools],
            "stream": False,
            "options": {"num_predict": request.output_limit},
        }

    @staticmethod
    def _native_messages(message: Message, names: dict[str, str]) -> list[dict]:
        if message.role == "user":
            return [{"role": "user", "content": "\n".join(b.text for b in message.content)}]
        if message.role == "assistant":
            text = "\n".join(b.text for b in message.content if isinstance(b, TextBlock))
            native: dict = {"role": "assistant", "content": text}
            calls = [b for b in message.content if isinstance(b, ToolCall)]
            if calls:
                native["tool_calls"] = [{"function": {"name": c.name, "arguments": c.arguments}}
                                        for c in calls]
                names.update({c.id: c.name for c in calls})
            return [native]
        results: list[dict] = []
        for block in message.content:
            assert isinstance(block, ToolResult)
            if block.call_id not in names:
                raise ProviderError("Tool result references an unknown call")
            results.append({"role": "tool", "tool_name": names[block.call_id],
                            "content": json.dumps(block.payload, separators=(",", ":"))})
        return results

    def _parse(self, payload: dict) -> LLMResponse:
        message = payload.get("message")
        if not isinstance(message, dict) or payload.get("done") is not True:
            raise ProviderError("Ollama returned an incomplete chat response")
        content: list[TextBlock | ToolCall] = []
        text = message.get("content")
        if isinstance(text, str) and text.strip():
            content.append(TextBlock(text=text))
        raw_calls = message.get("tool_calls") or []
        if not isinstance(raw_calls, list):
            raise ProviderError("Ollama returned malformed tool calls")
        for raw in raw_calls:
            function = raw.get("function") if isinstance(raw, dict) else None
            name = function.get("name") if isinstance(function, dict) else None
            if not isinstance(name, str) or not name:
                raise ProviderError("Ollama returned a tool call without a name")
            self._call_counter += 1
            arguments, error = function.get("arguments"), None
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except ValueError:
                    arguments, error = {}, "arguments are not valid JSON"
            if not isinstance(arguments, dict):
                arguments, error = {}, "arguments must be a JSON object"
            content.append(ToolCall(id=f"ollama_call_{self._call_counter}", name=name,
                                    arguments=arguments, arguments_error=error))
        has_calls = any(isinstance(b, ToolCall) for b in content)
        if payload.get("done_reason") == "length" and not has_calls:
            finish = "max_tokens"
        else:
            finish = "tool_calls" if has_calls else "stop"
        usage = Usage(
            input_tokens=payload.get("prompt_eval_count") if isinstance(payload.get("prompt_eval_count"), int) else None,
            output_tokens=payload.get("eval_count") if isinstance(payload.get("eval_count"), int) else None,
        )
        return LLMResponse(content=content, finish_reason=finish, usage=usage)

    async def generate(self, request: LLMRequest) -> LLMResponse:
        if not self._capabilities.tool_calling:
            raise ProviderError("Ollama model has not passed its health check")
        return self._parse(await self._post("/api/chat", self._serialize(request)))
