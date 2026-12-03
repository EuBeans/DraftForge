"""Local inference through a loopback vLLM server using its OpenAI-compatible chat/tool API."""

import json
import re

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
from .ollama import require_loopback_endpoint

_UNVERIFIED = ModelCapabilities(tool_calling=False, structured_output=False)
_PROBE_TOOL = {"type": "function", "function": {
    "name": "health_probe", "description": "Capability probe; never executed.",
    "parameters": {"type": "object", "properties": {}},
}}


class VLLMProvider:
    provider_id = "vllm"
    deployment_class = "local"

    def __init__(self, config: ProviderConfig, *, transport: httpx.AsyncBaseTransport | None = None):
        if config.provider != "vllm" or config.deployment_class != "local":
            raise ValueError("vLLM provider requires a local vLLM configuration")
        self._config = config
        self._base_url = require_loopback_endpoint(config.approved_endpoint, "vLLM")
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

    async def _request(self, method: str, path: str, body: dict | None = None) -> dict:
        try:
            async with self._client() as client:
                response = await client.request(method, path, json=body)
        except httpx.TimeoutException:
            raise ProviderError("vLLM request timed out") from None
        except httpx.HTTPError as exc:
            raise ProviderError(f"vLLM is unavailable: {type(exc).__name__}") from None
        if response.status_code != 200:
            raise ProviderError(f"vLLM returned HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError:
            raise ProviderError("vLLM returned a non-JSON response") from None
        if not isinstance(payload, dict):
            raise ProviderError("vLLM returned an unexpected response shape")
        return payload

    async def health_check(self) -> HealthStatus:
        self._capabilities = _UNVERIFIED
        try:
            listing = await self._request("GET", "/v1/models")
        except ProviderError as exc:
            return HealthStatus(available=False, message=str(exc))
        served = [m for m in listing.get("data") or [] if isinstance(m, dict)]
        model = next((m for m in served if m.get("id") == self._config.model), None)
        if model is None:
            names = ", ".join(str(m.get("id")) for m in served) or "none"
            return HealthStatus(available=False,
                                message=f"vLLM does not serve {self._config.model} (served: {names})")
        # vLLM rejects tool_choice=auto with HTTP 400 unless started with --enable-auto-tool-choice.
        try:
            await self._request("POST", "/v1/chat/completions", {
                "model": self._config.model, "max_tokens": 1, "tools": [_PROBE_TOOL],
                "tool_choice": "auto", "messages": [{"role": "user", "content": "ping"}],
                "chat_template_kwargs": {"enable_thinking": False},
            })
        except ProviderError as exc:
            return HealthStatus(available=False,
                                message=f"vLLM tool-calling probe failed ({exc}); start vLLM with "
                                        "--enable-auto-tool-choice and a --tool-call-parser")
        context = model.get("max_model_len")
        self._capabilities = ModelCapabilities(
            tool_calling=True, structured_output=True,
            context_window=context if isinstance(context, int) else None,
        )
        return HealthStatus(available=True, message=f"Local vLLM model {self._config.model} supports tools")

    def _serialize(self, request: LLMRequest) -> dict:
        messages: list[dict] = [{"role": "system", "content": request.system_prompt}]
        for message in request.messages:
            messages.extend(self._native_messages(message))
        body: dict = {
            "model": self._config.model,
            "messages": messages,
            "max_tokens": request.output_limit,
            "stream": False,
            "chat_template_kwargs": {"enable_thinking": self._config.enable_thinking},
        }
        if request.tools:
            body["tools"] = [{"type": "function", "function": {
                "name": t.name, "description": t.description, "parameters": t.input_schema,
            }} for t in request.tools]
            body["tool_choice"] = "required" if request.tool_required else "auto"
        return body

    @staticmethod
    def _native_messages(message: Message) -> list[dict]:
        if message.role == "user":
            return [{"role": "user", "content": "\n".join(b.text for b in message.content)}]
        if message.role == "assistant":
            text = "\n".join(b.text for b in message.content if isinstance(b, TextBlock))
            native: dict = {"role": "assistant", "content": text}
            calls = [b for b in message.content if isinstance(b, ToolCall)]
            if calls:
                native["tool_calls"] = [{"id": c.id, "type": "function", "function": {
                    "name": c.name, "arguments": json.dumps(c.arguments, separators=(",", ":")),
                }} for c in calls]
            return [native]
        results: list[dict] = []
        for block in message.content:
            assert isinstance(block, ToolResult)
            results.append({"role": "tool", "tool_call_id": block.call_id,
                            "content": json.dumps(block.payload, separators=(",", ":"))})
        return results

    @staticmethod
    def _decode_nested(arguments: dict, schema: dict | None) -> dict:
        # vLLM's XML-style tool parsers (e.g. qwen3_coder) return parameters whose schema
        # lacks an explicit object/array "type" (such as $ref) as raw JSON strings.
        properties = schema.get("properties") if isinstance(schema, dict) else None
        if not isinstance(properties, dict):
            return arguments
        decoded = dict(arguments)
        for key, value in arguments.items():
            prop = properties.get(key)
            if not isinstance(value, str) or not isinstance(prop, dict) or prop.get("type") == "string":
                continue
            stripped = value.strip()
            if not stripped.startswith(("{", "[")):
                continue
            try:
                decoded[key] = json.loads(stripped)
            except ValueError:
                try:
                    repaired = json.loads(VLLMProvider._balance_brackets(stripped))
                except ValueError:
                    continue
                if isinstance(repaired, dict if stripped[0] == "{" else list):
                    decoded[key] = repaired
        return decoded

    def _recover_leaked_call(self, text: str, schemas: dict[str, dict]) -> ToolCall | None:
        """Recover one Qwen XML-style call (<function=name><parameter=key>value) the server's tool
        parser left in plain text. Only allowlisted tool names and declared parameters are kept."""
        if "<tool_call>" not in text and "<function=" not in text:
            return None
        tags = re.findall(r"<(function|parameter)=([A-Za-z_][\w]*)>", text)
        name = next((value for _, value in tags if value in schemas), None)
        if name is None:
            return None
        properties = schemas[name].get("properties")
        properties = properties if isinstance(properties, dict) else {}
        arguments: dict[str, object] = {}
        pattern = r"<parameter=(\w+)>(.*?)(?=</parameter>|<parameter=|</function>|</tool_call>|$)"
        for key, value in re.findall(pattern, text, flags=re.DOTALL):
            if key != name and key in properties:
                arguments[key] = value.strip()
        arguments = self._decode_nested(arguments, schemas[name])
        required = schemas[name].get("required")
        if isinstance(required, list) and any(key not in arguments for key in required):
            return None
        self._call_counter += 1
        return ToolCall(id=f"vllm_call_{self._call_counter}", name=name, arguments=arguments)

    @staticmethod
    def _balance_brackets(text: str) -> str:
        # Local models sometimes miscount closing brackets in long nested JSON. Insert missing
        # closers and drop unmatched ones (outside string literals); domain validation still applies.
        # A "{" right after a comma inside an object is never valid JSON: the model forgot to close
        # the previous array item (e.g. `{"entity": {...}, {"action": ...`), so close it there.
        pairs = {"}": "{", "]": "["}
        closers = {"{": "}", "[": "]"}
        out: list[str] = []
        stack: list[str] = []
        in_string = escaped = False
        for ch in text:
            if in_string:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_string = False
                out.append(ch)
                continue
            if ch == '"':
                in_string = True
            elif ch in closers:
                if ch == "{" and stack and stack[-1] == "{" and "[" in stack:
                    comma = len(out)
                    while comma and out[comma - 1].isspace():
                        comma -= 1
                    if comma and out[comma - 1] == ",":
                        while stack[-1] == "{":
                            stack.pop()
                            out.insert(comma - 1, "}")
                stack.append(ch)
            elif ch in pairs:
                if pairs[ch] not in stack:
                    continue
                while stack[-1] != pairs[ch]:
                    out.append(closers[stack.pop()])
                stack.pop()
            out.append(ch)
        out.extend(closers[c] for c in reversed(stack))
        return "".join(out)

    def _parse(self, payload: dict, tools: list | None = None) -> LLMResponse:
        schemas = {t.name: t.input_schema for t in tools or []}
        choices = payload.get("choices")
        choice = choices[0] if isinstance(choices, list) and choices else None
        message = choice.get("message") if isinstance(choice, dict) else None
        if not isinstance(message, dict):
            raise ProviderError("vLLM returned an incomplete chat response")
        content: list[TextBlock | ToolCall] = []
        text = message.get("content")
        if isinstance(text, str) and text.strip():
            content.append(TextBlock(text=text))
        # Reasoning fields (reasoning_content/reasoning) are intentionally not exposed.
        raw_calls = message.get("tool_calls") or []
        if not isinstance(raw_calls, list):
            raise ProviderError("vLLM returned malformed tool calls")
        for raw in raw_calls:
            function = raw.get("function") if isinstance(raw, dict) else None
            name = function.get("name") if isinstance(function, dict) else None
            if not isinstance(name, str) or not name:
                raise ProviderError("vLLM returned a tool call without a name")
            # Internal IDs keep call/result pairing stable even if the server reuses IDs.
            self._call_counter += 1
            arguments, error = function.get("arguments"), None
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments) if arguments.strip() else {}
                except ValueError:
                    arguments, error = {}, "arguments are not valid JSON"
            if not isinstance(arguments, dict):
                arguments, error = {}, "arguments must be a JSON object"
            elif error is None:
                arguments = self._decode_nested(arguments, schemas.get(name))
            content.append(ToolCall(id=f"vllm_call_{self._call_counter}", name=name,
                                    arguments=arguments, arguments_error=error))
        if not raw_calls and isinstance(text, str):
            leaked = self._recover_leaked_call(text, schemas)
            if leaked is not None:
                content = [leaked]
        has_calls = any(isinstance(b, ToolCall) for b in content)
        if choice.get("finish_reason") == "length" and not has_calls:
            finish = "max_tokens"
        else:
            finish = "tool_calls" if has_calls else "stop"
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        prompt, completion = usage.get("prompt_tokens"), usage.get("completion_tokens")
        return LLMResponse(content=content, finish_reason=finish, usage=Usage(
            input_tokens=prompt if isinstance(prompt, int) else None,
            output_tokens=completion if isinstance(completion, int) else None,
        ))

    async def generate(self, request: LLMRequest) -> LLMResponse:
        if not self._capabilities.tool_calling:
            raise ProviderError("vLLM model has not passed its health check")
        return self._parse(await self._request("POST", "/v1/chat/completions", self._serialize(request)),
                           request.tools)
