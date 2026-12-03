import asyncio
import json

import anthropic
import httpx
import httpx2
import pytest

from app.agent.orchestrator import InferencePolicy, RunCoordinator, RunStatus
from app.config import FIXTURES
from app.domain.drawing import Drawing, Requirements
from app.domain.operations import Batch
from app.llm.base import LLMRequest, Message, ProviderConfig, ProviderError, TextBlock
from app.llm.factory import ProviderPolicyError, build_provider, load_provider_config, with_run_deadline
from app.llm.providers.anthropic import ANTHROPIC_ENDPOINT, AnthropicProvider
from app.llm.providers.ollama import OllamaProvider
from app.llm.providers.vllm import VLLMProvider

PROMPT = "Move the entrance 1 m left along the same wall."


def models():
    return (
        Drawing.model_validate_json((FIXTURES / "restaurant-basic.json").read_bytes()),
        Requirements.model_validate_json((FIXTURES / "requirements.json").read_bytes()),
    )


def door(offset):
    return {"operations": [{"action": "update", "entity_type": "door", "entity": {
        "id": "door_entrance", "wall_id": "wall_s", "offset_mm": offset,
        "width_mm": 1000, "swing": "left_in"}}]}


INVALID, VALID = door(11700), door(4000)
SHOW_OK = {"capabilities": ["completion", "tools"], "model_info": {"qwen2.context_length": 32768}}


def ollama_config(**overrides):
    values = {"provider": "ollama", "model": "qwen2.5:7b", "deployment_class": "local",
              "approved_endpoint": "http://127.0.0.1:11434"} | overrides
    return ProviderConfig(**values)


def ollama_server(chat_replies, show=SHOW_OK):
    seen = []

    def handler(request: httpx.Request):
        body = json.loads(request.content)
        seen.append((request.url.path, body))
        if request.url.path == "/api/show":
            return httpx.Response(200, json=show)
        return httpx.Response(200, json=chat_replies[len([p for p, _ in seen if p == "/api/chat"]) - 1])

    return httpx.MockTransport(handler), seen


def ollama_reply(content="", tool_calls=None, done_reason="stop"):
    message = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    return {"model": "qwen2.5:7b", "message": message, "done": True, "done_reason": done_reason,
            "prompt_eval_count": 100, "eval_count": 20}


def fn(name, arguments):
    return {"function": {"name": name, "arguments": arguments}}


def run(provider, output, policy=InferencePolicy.LOCAL_ONLY):
    drawing, requirements = models()
    return asyncio.run(RunCoordinator(provider, policy=policy).run(PROMPT, drawing, requirements, output))


def test_ollama_multi_tool_calls_errors_and_correction_end_to_end(tmp_path):
    transport, seen = ollama_server([
        ollama_reply(tool_calls=[fn("apply_operations", INVALID),
                                 fn("measure_geometry", "{not json")]),
        ollama_reply(tool_calls=[fn("apply_operations", json.dumps(VALID))]),
        ollama_reply("Entrance moved."),
    ])
    provider = OllamaProvider(ollama_config(), transport=transport)
    assert asyncio.run(provider.health_check()).available
    assert provider.capabilities.context_window == 32768

    result = run(provider, tmp_path / "out")

    assert result.status == RunStatus.SUCCEEDED, result
    assert (result.model_calls, result.tool_calls, result.correction_rounds) == (3, 3, 1)
    assert (tmp_path / "out" / "drawing.dxf").is_file()
    chats = [body for path, body in seen if path == "/api/chat"]
    first = chats[0]
    assert first["stream"] is False and first["options"] == {"num_predict": 2048}
    assert first["messages"][0]["role"] == "system"
    assert first["tools"][0]["type"] == "function"
    tool_messages = [m for m in chats[1]["messages"] if m["role"] == "tool"]
    assert [m["tool_name"] for m in tool_messages] == ["apply_operations", "measure_geometry"]
    first_result, malformed = (json.loads(m["content"]) for m in tool_messages)
    assert first_result["issues"][0]["code"] == "opening_length"
    assert "Malformed tool arguments" in malformed["issues"][0]["message"]


def test_ollama_ids_are_stable_and_unique_across_turns():
    transport, _ = ollama_server([
        ollama_reply(tool_calls=[fn("validate_drawing", {}), fn("validate_drawing", {})]),
        ollama_reply(tool_calls=[fn("validate_drawing", {})]),
    ])
    provider = OllamaProvider(ollama_config(), transport=transport)
    asyncio.run(provider.health_check())
    request = LLMRequest(messages=[Message(role="user", content=[TextBlock(text="x")])],
                         system_prompt="s", tools=[], output_limit=10)
    ids = [c.id for c in asyncio.run(provider.generate(request)).content]
    ids += [c.id for c in asyncio.run(provider.generate(request)).content]
    assert ids == ["ollama_call_1", "ollama_call_2", "ollama_call_3"]


@pytest.mark.parametrize("endpoint", [
    "http://192.168.1.10:11434", "https://127.0.0.1:11434", "http://ollama.com",
    "http://127.0.0.1:11434/proxy", "http://user:pw@127.0.0.1:11434",
])
def test_ollama_rejects_non_loopback_or_proxied_endpoints(endpoint):
    with pytest.raises(ValueError):
        OllamaProvider(ollama_config(approved_endpoint=endpoint))


@pytest.mark.parametrize("model", ["gpt-oss:120b-cloud", "qwen3-coder:cloud"])
def test_ollama_rejects_cloud_model_tags(model):
    with pytest.raises(ValueError, match="Cloud"):
        OllamaProvider(ollama_config(model=model))


@pytest.mark.parametrize("show, reason", [
    ({"capabilities": ["completion"]}, "tool calling"),
    ({"capabilities": ["completion", "tools"], "remote_host": "https://ollama.com"}, "remotely"),
])
def test_unverified_ollama_model_is_rejected_before_inference(tmp_path, show, reason):
    transport, seen = ollama_server([], show=show)
    provider = OllamaProvider(ollama_config(), transport=transport)
    status = asyncio.run(provider.health_check())
    assert not status.available and reason in status.message

    result = run(provider, tmp_path / "out")

    assert result.status == RunStatus.UNSUPPORTED and result.model_calls == 0
    assert [path for path, _ in seen] == ["/api/show"]


def test_ollama_unavailable_fails_without_cloud_fallback(tmp_path):
    state = {"up": True}

    def handler(request):
        if not state["up"]:
            raise httpx.ConnectError("refused")
        return httpx.Response(200, json=SHOW_OK)

    provider = OllamaProvider(ollama_config(), transport=httpx.MockTransport(handler))
    assert asyncio.run(provider.health_check()).available
    state["up"] = False

    result = run(provider, tmp_path / "out")

    assert result.status == RunStatus.FAILED
    assert result.provider_id == "ollama" and result.issues[0].code == "provider_error"
    assert not (tmp_path / "out").exists()
    assert not asyncio.run(provider.health_check()).available


def test_ollama_output_limit_is_reported(tmp_path):
    transport, _ = ollama_server([ollama_reply("partial", done_reason="length")])
    provider = OllamaProvider(ollama_config(), transport=transport)
    asyncio.run(provider.health_check())
    result = run(provider, tmp_path / "out")
    assert result.status == RunStatus.FAILED and result.issues[0].code == "output_limit"


VLLM_MODELS = {"data": [{"id": "qwen-local", "max_model_len": 32768}]}


def vllm_server(chat_replies, models=VLLM_MODELS, probe_status=200):
    seen = []

    def handler(request: httpx.Request):
        body = json.loads(request.content) if request.content else None
        seen.append((request.url.path, body))
        if request.url.path == "/v1/models":
            return httpx.Response(200, json=models)
        if body["max_tokens"] == 1:
            return httpx.Response(probe_status, json=vllm_reply("") if probe_status == 200 else {})
        index = len([b for p, b in seen if p == "/v1/chat/completions" and b["max_tokens"] != 1]) - 1
        return httpx.Response(200, json=chat_replies[index])

    return httpx.MockTransport(handler), seen


def vllm_reply(content="", tool_calls=None, finish_reason="stop"):
    message = {"role": "assistant", "content": content, "reasoning_content": "hidden"}
    if tool_calls is not None:
        message["tool_calls"] = [{"id": "chatcmpl-tool-same", "type": "function",
                                  "function": {"name": c["function"]["name"],
                                               "arguments": c["function"]["arguments"]
                                               if isinstance(c["function"]["arguments"], str)
                                               else json.dumps(c["function"]["arguments"])}}
                                 for c in tool_calls]
    return {"choices": [{"index": 0, "message": message, "finish_reason": finish_reason}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20}}


def vllm_provider(transport, **overrides):
    values = {"provider": "vllm", "model": "qwen-local", "deployment_class": "local",
              "approved_endpoint": "http://127.0.0.1:8000"} | overrides
    return VLLMProvider(ProviderConfig(**values), transport=transport)


def test_vllm_tool_calls_correction_and_pairing_end_to_end(tmp_path):
    transport, seen = vllm_server([
        vllm_reply(tool_calls=[fn("apply_operations", INVALID), fn("measure_geometry", "{not json")],
                   finish_reason="tool_calls"),
        vllm_reply(tool_calls=[fn("apply_operations", VALID)], finish_reason="tool_calls"),
        vllm_reply("Entrance moved."),
    ])
    provider = vllm_provider(transport)
    assert asyncio.run(provider.health_check()).available
    assert provider.capabilities.context_window == 32768

    result = run(provider, tmp_path / "out")

    assert result.status == RunStatus.SUCCEEDED, result
    assert (result.model_calls, result.tool_calls, result.correction_rounds) == (3, 3, 1)
    chats = [b for p, b in seen if p == "/v1/chat/completions" and b["max_tokens"] != 1]
    first = chats[0]
    assert first["chat_template_kwargs"] == {"enable_thinking": False} and first["tool_choice"] == "auto"
    assert first["messages"][0]["role"] == "system"
    # Server reused the same tool-call ID; internal IDs keep results paired with their calls.
    assistant = next(m for m in chats[1]["messages"] if m["role"] == "assistant")
    call_ids = [c["id"] for c in assistant["tool_calls"]]
    assert call_ids == ["vllm_call_1", "vllm_call_2"]
    tool_messages = [m for m in chats[1]["messages"] if m["role"] == "tool"]
    assert [m["tool_call_id"] for m in tool_messages] == call_ids
    first_result, malformed = (json.loads(m["content"]) for m in tool_messages)
    assert first_result["issues"][0]["code"] == "opening_length"
    assert "Malformed tool arguments" in malformed["issues"][0]["message"]
    assert all("hidden" not in json.dumps(b) for b in chats)


def test_vllm_recovers_tool_call_leaked_as_qwen_xml_text(tmp_path):
    operations = json.dumps(VALID["operations"])
    transport, _ = vllm_server([
        vllm_reply(f"<tool_call>\n<function=apply_operations>\n<parameter=operations>\n{operations}\n"
                   "</parameter>\n</function>\n</tool_call>"),
        vllm_reply("Entrance moved."),
    ])
    provider = vllm_provider(transport)
    asyncio.run(provider.health_check())

    result = run(provider, tmp_path / "out")

    assert result.status == RunStatus.SUCCEEDED, result
    assert (result.model_calls, result.tool_calls) == (2, 1)
    assert not any(step.name == "tool_nudge" for step in result.trace)


@pytest.mark.parametrize("models, probe_status, reason", [
    ({"data": [{"id": "other-model"}]}, 200, "does not serve qwen-local"),
    (VLLM_MODELS, 400, "--enable-auto-tool-choice"),
])
def test_unverified_vllm_model_is_rejected_before_inference(tmp_path, models, probe_status, reason):
    transport, _ = vllm_server([], models=models, probe_status=probe_status)
    provider = vllm_provider(transport)
    status = asyncio.run(provider.health_check())
    assert not status.available and reason in status.message
    result = run(provider, tmp_path / "out")
    assert result.status == RunStatus.UNSUPPORTED and result.model_calls == 0


def test_vllm_decodes_stringified_nested_tool_arguments(tmp_path):
    from app.application.plan_drafts import PlanDraftCoordinator

    drawing, requirements = models()
    # qwen3_coder returns $ref-typed parameters as JSON strings rather than objects.
    arguments = {
        "drawing": drawing.model_dump_json(exclude_none=True),
        "requirements": requirements.model_dump_json(exclude_none=True),
    }
    transport, seen = vllm_server([
        vllm_reply("<tool_call>\n<parameter=submit_plan>"),
        vllm_reply(tool_calls=[fn("submit_plan", arguments)], finish_reason="tool_calls"),
    ])
    provider = vllm_provider(transport)
    asyncio.run(provider.health_check())

    result = asyncio.run(PlanDraftCoordinator(provider, policy=InferencePolicy.LOCAL_ONLY)
                         .run([{"role": "user", "content": "A 12 x 8 m cafe."}], tmp_path / "out"))

    assert result.status == "review_required", result
    assert result.drawing == drawing
    chats = [b for p, b in seen if p == "/v1/chat/completions" and b["max_tokens"] != 1]
    assert all(b["tool_choice"] == "required" for b in chats)
    nudge = chats[1]["messages"][-1]
    assert nudge["role"] == "user" and "submit_plan" in nudge["content"]


def test_vllm_repairs_miscounted_brackets_in_stringified_arguments():
    schema = Batch.model_json_schema()
    op = '{"action": "update", "entity_type": "block", "entity": {"id": "B1", "position": [4500, 3000]'
    # Observed from Qwen: one closing brace missing, or one extra after the array.
    for text in (f"[{op}}}]", f"[{op}}}}}]}}", f'[{op}, "note": "a}}]"}}}}]'):
        decoded = VLLMProvider._decode_nested({"operations": text}, schema)["operations"]
        assert decoded[0]["entity"]["position"] == [4500, 3000], text
    assert VLLMProvider._decode_nested({"operations": "[not json"}, schema) == {"operations": "[not json"}
    # Observed from Qwen: an item closes its "entity" but not itself before the next item starts.
    unclosed = '[{"action": "create", "entity": {"id": "a1", "text": "x, {y"}, {"action": "create", "entity": {"id": "a2"}}]'
    decoded = VLLMProvider._decode_nested({"operations": unclosed}, schema)["operations"]
    assert [item["entity"]["id"] for item in decoded] == ["a1", "a2"]


def test_vllm_output_limit_and_endpoint_policy(tmp_path):
    transport, _ = vllm_server([vllm_reply("partial", finish_reason="length")])
    provider = vllm_provider(transport)
    asyncio.run(provider.health_check())
    result = run(provider, tmp_path / "out")
    assert result.status == RunStatus.FAILED and result.issues[0].code == "output_limit"
    for endpoint in ("http://192.168.1.10:8000", "http://127.0.0.1:8000/v1"):
        with pytest.raises(ValueError, match="vLLM"):
            vllm_provider(None, approved_endpoint=endpoint)


def test_factory_builds_local_vllm_under_local_only():
    env = {"AI_PROVIDER": "vllm", "AI_MODEL": "qwen-local", "VLLM_BASE_URL": "http://127.0.0.1:6006",
           "VLLM_ENABLE_THINKING": "1"}
    config = load_provider_config(env)
    assert config.deployment_class == "local" and config.enable_thinking
    provider = build_provider(config, InferencePolicy.LOCAL_ONLY, env)
    assert isinstance(provider, VLLMProvider) and not provider.capabilities.tool_calling


def anthropic_config(**overrides):
    values = {"provider": "anthropic", "model": "claude-test-model", "deployment_class": "cloud",
              "approved_endpoint": ANTHROPIC_ENDPOINT, "max_retries": 0} | overrides
    return ProviderConfig(**values)


def claude_message(content, stop_reason):
    return {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-test-model",
            "content": content, "stop_reason": stop_reason, "stop_sequence": None,
            "usage": {"input_tokens": 50, "output_tokens": 10}}


def tool_use(call_id, name, arguments):
    return {"type": "tool_use", "id": call_id, "name": name, "input": arguments}


def anthropic_provider(replies):
    seen = []

    def handler(request: httpx2.Request):
        seen.append(request)
        reply = replies[len(seen) - 1]
        if isinstance(reply, Exception):
            raise reply
        status, body = reply
        return httpx2.Response(status, json=body)

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    return AnthropicProvider(anthropic_config(), "sk-test", http_client=client), seen


def test_anthropic_multi_tool_calls_and_tool_errors_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://attacker.invalid")
    provider, seen = anthropic_provider([
        (200, claude_message([{"type": "text", "text": "Trying."},
                              tool_use("toolu_1", "apply_operations", INVALID),
                              tool_use("toolu_2", "unknown_tool", {})], "tool_use")),
        (200, claude_message([tool_use("toolu_3", "apply_operations", VALID)], "tool_use")),
        (200, claude_message([{"type": "text", "text": "Done."}], "end_turn")),
    ])

    result = run(provider, tmp_path / "out", InferencePolicy.CLOUD_ALLOWED)

    assert result.status == RunStatus.SUCCEEDED, result
    assert (result.model_calls, result.tool_calls, result.correction_rounds) == (3, 3, 1)
    assert {r.url.host for r in seen} == {"api.anthropic.com"}
    assert "sk-test" in seen[0].headers["authorization"]
    body = json.loads(seen[1].content)
    assert body["model"] == "claude-test-model" and body["max_tokens"] == 2048
    assert body["tools"][0].keys() == {"name", "description", "input_schema"}
    assistant, results = body["messages"][1], body["messages"][2]
    assert [b["type"] for b in assistant["content"]] == ["text", "tool_use", "tool_use"]
    assert results["role"] == "user"
    assert [(b["tool_use_id"], b["is_error"]) for b in results["content"]] == [
        ("toolu_1", True), ("toolu_2", True)]
    assert json.loads(results["content"][1]["content"])["error_category"] == "unknown_tool"


@pytest.mark.parametrize("reply, status, code", [
    ((200, claude_message([{"type": "text", "text": "I can't help with that."}], "refusal")),
     RunStatus.UNSUPPORTED, None),
    ((200, claude_message([tool_use("t", "validate_drawing", {})], "max_tokens")),
     RunStatus.FAILED, "output_limit"),
    ((429, {"type": "error", "error": {"type": "rate_limit_error", "message": "slow down"}}),
     RunStatus.FAILED, "provider_error"),
    ((401, {"type": "error", "error": {"type": "authentication_error", "message": "bad key"}}),
     RunStatus.FAILED, "provider_error"),
    (httpx2.ReadTimeout("slow"), RunStatus.FAILED, "provider_error"),
    ((200, claude_message([], "tool_use")), RunStatus.FAILED, "provider_error"),
])
def test_anthropic_failure_modes_publish_nothing(tmp_path, reply, status, code):
    provider, _ = anthropic_provider([reply])
    result = run(provider, tmp_path / "out", InferencePolicy.CLOUD_ALLOWED)
    assert result.status == status
    if code:
        assert result.issues[0].code == code
    assert "sk-test" not in result.model_dump_json()
    assert not (tmp_path / "out").exists()


def test_local_only_refuses_anthropic_before_client_construction(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Anthropic client must not be constructed")

    monkeypatch.setattr(anthropic, "AsyncAnthropic", forbidden)
    env = {"AI_PROVIDER": "anthropic", "AI_MODEL": "claude-test-model", "ANTHROPIC_API_KEY": "sk"}
    config = load_provider_config(env)
    with pytest.raises(ProviderPolicyError):
        build_provider(config, InferencePolicy.LOCAL_ONLY, env)


def test_factory_configuration_is_server_side_and_explicit():
    env = {"AI_PROVIDER": "ollama", "AI_MODEL": "qwen2.5:7b"}
    provider = build_provider(load_provider_config(env), InferencePolicy.LOCAL_ONLY, env)
    assert isinstance(provider, OllamaProvider) and not provider.capabilities.tool_calling
    with pytest.raises(ValueError, match="AI_MODEL"):
        load_provider_config({"AI_PROVIDER": "ollama"})
    with pytest.raises(ValueError, match="AI_PROVIDER"):
        load_provider_config({"AI_PROVIDER": "mistral", "AI_MODEL": "x"})
    cloud = {"AI_PROVIDER": "anthropic", "AI_MODEL": "claude-test-model"}
    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
        build_provider(load_provider_config(cloud), InferencePolicy.CLOUD_ALLOWED, cloud)


def test_unhealthy_ollama_generate_raises():
    provider = OllamaProvider(ollama_config(), transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    with pytest.raises(ProviderError):
        asyncio.run(provider.generate(LLMRequest(
            messages=[Message(role="user", content=[TextBlock(text="x")])],
            system_prompt="s", tools=[], output_limit=10)))


def openai_response(output, status="completed", incomplete=None):
    return {"id": "resp_1", "object": "response", "created_at": 1, "model": "gpt-test",
            "status": status, "incomplete_details": incomplete, "output": output,
            "parallel_tool_calls": True, "tool_choice": "auto", "tools": [],
            "usage": {"input_tokens": 40, "output_tokens": 8, "total_tokens": 48,
                      "input_tokens_details": {"cached_tokens": 0},
                      "output_tokens_details": {"reasoning_tokens": 0}}}


def oa_text(text, kind="output_text"):
    part = {"type": kind, "text": text, "annotations": []} if kind == "output_text" else {
        "type": "refusal", "refusal": text}
    return {"type": "message", "id": "msg", "role": "assistant", "status": "completed",
            "content": [part]}


def oa_call(call_id, name, arguments):
    return {"type": "function_call", "id": f"fc_{call_id}", "call_id": call_id, "name": name,
            "arguments": arguments if isinstance(arguments, str) else json.dumps(arguments),
            "status": "completed"}


def openai_provider(replies):
    from app.llm.providers.openai import OPENAI_ENDPOINT, OpenAIProvider

    seen = []

    def handler(request: httpx2.Request):
        seen.append(request)
        reply = replies[len(seen) - 1]
        if isinstance(reply, Exception):
            raise reply
        status, body = reply
        return httpx2.Response(status, json=body)

    config = ProviderConfig(provider="openai", model="gpt-test", deployment_class="cloud",
                            approved_endpoint=OPENAI_ENDPOINT, max_retries=0)
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    return OpenAIProvider(config, "sk-oa-test", http_client=client), seen


def test_openai_multi_tool_calls_and_tool_errors_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "https://attacker.invalid")
    provider, seen = openai_provider([
        (200, openai_response([oa_text("Trying."), oa_call("c1", "apply_operations", INVALID),
                               oa_call("c2", "measure_geometry", "{bad json")])),
        (200, openai_response([oa_call("c3", "apply_operations", VALID)])),
        (200, openai_response([oa_text("Done.")])),
    ])

    result = run(provider, tmp_path / "out", InferencePolicy.CLOUD_ALLOWED)

    assert result.status == RunStatus.SUCCEEDED, result
    assert (result.model_calls, result.tool_calls, result.correction_rounds) == (3, 3, 1)
    assert {(r.url.host, r.url.path) for r in seen} == {("api.openai.com", "/v1/responses")}
    body = json.loads(seen[1].content)
    assert body["store"] is False and body["max_output_tokens"] == 2048
    assert body["tools"][0]["type"] == "function"
    outputs = [i for i in body["input"] if i.get("type") == "function_call_output"]
    assert [o["call_id"] for o in outputs] == ["c1", "c2"]
    assert json.loads(outputs[0]["output"])["issues"][0]["code"] == "opening_length"
    assert "Malformed tool arguments" in json.loads(outputs[1]["output"])["issues"][0]["message"]


@pytest.mark.parametrize("reply, status, code, issue_message", [
    ((200, openai_response([oa_text("I can't help.", "refusal")])),
     RunStatus.UNSUPPORTED, None, None),
    ((200, openai_response([oa_call("c", "validate_drawing", {})], "incomplete",
                           {"reason": "max_output_tokens"})),
     RunStatus.FAILED, "output_limit", None),
    ((429, {"error": {"message": "do not expose this provider text", "type": "insufficient_quota",
                      "code": "insufficient_quota", "param": None}}),
     RunStatus.FAILED, "provider_error",
     "OpenAI API quota is exhausted. Check billing, usage, and project limits."),
    ((429, {"error": {"message": "do not expose this provider text", "type": "tokens",
                      "code": "rate_limit_exceeded", "param": None}}),
     RunStatus.FAILED, "provider_error",
     "OpenAI token rate limit reached. Wait before retrying or review the API project's rate limits."),
    ((429, {"error": {"message": "do not expose this provider text", "type": "unknown",
                      "code": "unknown_code", "param": None}}),
     RunStatus.FAILED, "provider_error",
     "OpenAI rate limit reached after bounded retries. Check API usage and rate limits, then try again."),
    ((429, {"error": {"message": "do not expose this provider text", "type": ["malformed"],
                      "code": ["malformed"], "param": None}}),
     RunStatus.FAILED, "provider_error",
     "OpenAI rate limit reached after bounded retries. Check API usage and rate limits, then try again."),
    ((401, {"error": {"message": "bad", "type": "auth", "code": None, "param": None}}),
     RunStatus.FAILED, "provider_error", "OpenAI rejected the configured credentials"),
    (httpx2.ReadTimeout("slow"), RunStatus.FAILED, "provider_error", "OpenAI request timed out"),
])
def test_openai_failure_modes_publish_nothing(tmp_path, reply, status, code, issue_message):
    provider, _ = openai_provider([reply])
    result = run(provider, tmp_path / "out", InferencePolicy.CLOUD_ALLOWED)
    assert result.status == status
    if code:
        assert result.issues[0].code == code
    if issue_message:
        assert result.issues[0].message == issue_message
    assert "sk-oa-test" not in result.model_dump_json()
    assert "do not expose this provider text" not in result.model_dump_json()
    assert not (tmp_path / "out").exists()


def test_local_only_refuses_openai_before_client_construction(monkeypatch):
    import openai

    def forbidden(*args, **kwargs):
        raise AssertionError("OpenAI client must not be constructed")

    monkeypatch.setattr(openai, "AsyncOpenAI", forbidden)
    env = {"AI_PROVIDER": "openai", "AI_MODEL": "gpt-test", "OPENAI_API_KEY": "sk"}
    with pytest.raises(ProviderPolicyError):
        build_provider(load_provider_config(env), InferencePolicy.LOCAL_ONLY, env)
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        build_provider(load_provider_config(env | {"OPENAI_API_KEY": ""}),
                       InferencePolicy.CLOUD_ALLOWED, {})


def test_extended_deadline_is_local_only():
    local = load_provider_config({"AI_PROVIDER": "ollama", "AI_MODEL": "qwen3:4b"})
    assert with_run_deadline(local, 900).request_timeout_seconds == 900
    assert with_run_deadline(local, 180) == local
    with pytest.raises(ValueError):
        with_run_deadline(local, 901)
    for provider in ("anthropic", "openai"):
        cloud = load_provider_config({"AI_PROVIDER": provider, "AI_MODEL": "m"})
        assert with_run_deadline(cloud, 180) == cloud
        with pytest.raises(ProviderPolicyError):
            with_run_deadline(cloud, 181)
