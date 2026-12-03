"""Builds the provider for a run from trusted server-side configuration."""

from collections.abc import Mapping

from ..agent.orchestrator import DEFAULT_DEADLINE_SECONDS, MAX_LOCAL_DEADLINE_SECONDS, InferencePolicy
from .base import LLMProvider, ProviderConfig

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_VLLM_URL = "http://127.0.0.1:8000"


class ProviderPolicyError(ValueError):
    """Configuration is refused before any provider client is constructed."""


def load_provider_config(env: Mapping[str, str]) -> ProviderConfig:
    provider = env.get("AI_PROVIDER", "").strip().lower()
    model = env.get("AI_MODEL", "").strip()
    if not model:
        raise ValueError("AI_MODEL must name an installed local model or a verified Claude model ID")
    if provider == "ollama":
        return ProviderConfig(provider="ollama", model=model, deployment_class="local",
                              approved_endpoint=env.get("OLLAMA_BASE_URL", DEFAULT_OLLAMA_URL))
    if provider == "vllm":
        thinking = env.get("VLLM_ENABLE_THINKING", "").strip().lower() in ("1", "true", "yes")
        return ProviderConfig(provider="vllm", model=model, deployment_class="local",
                              approved_endpoint=env.get("VLLM_BASE_URL", DEFAULT_VLLM_URL),
                              enable_thinking=thinking)
    if provider == "anthropic":
        from .providers.anthropic import ANTHROPIC_ENDPOINT

        return ProviderConfig(provider="anthropic", model=model, deployment_class="cloud",
                              approved_endpoint=ANTHROPIC_ENDPOINT)
    if provider == "openai":
        from .providers.openai import OPENAI_ENDPOINT

        return ProviderConfig(provider="openai", model=model, deployment_class="cloud",
                              approved_endpoint=OPENAI_ENDPOINT)
    raise ValueError("AI_PROVIDER must be 'ollama', 'vllm', 'anthropic' or 'openai'")


def configured_provider_ids(env: Mapping[str, str]) -> list[str]:
    """AI_PROVIDERS lists every provider the user may pick (e.g. "vllm,openai"); AI_PROVIDER alone still works."""
    raw = env.get("AI_PROVIDERS", "").strip() or env.get("AI_PROVIDER", "").strip()
    ids: list[str] = []
    for item in raw.split(","):
        item = item.strip().lower()
        if item and item not in ids:
            ids.append(item)
    return ids


def load_provider_configs(env: Mapping[str, str]) -> list[ProviderConfig]:
    """One config per configured provider. Each model comes from <PROVIDER>_MODEL, else AI_MODEL
    for AI_PROVIDER (or for the only configured provider)."""
    ids = configured_provider_ids(env)
    primary = env.get("AI_PROVIDER", "").strip().lower()
    configs = []
    for provider_id in ids:
        model = env.get(f"{provider_id.upper()}_MODEL", "").strip()
        if not model and (provider_id == primary or len(ids) == 1):
            model = env.get("AI_MODEL", "").strip()
        if not model:
            raise ValueError(f"Set {provider_id.upper()}_MODEL to the model for {provider_id}")
        configs.append(load_provider_config({**env, "AI_PROVIDER": provider_id, "AI_MODEL": model}))
    return configs


def with_run_deadline(config: ProviderConfig, seconds: float) -> ProviderConfig:
    """Extends request timeout for a longer run; deadlines above the default are local-only."""
    if seconds > DEFAULT_DEADLINE_SECONDS and config.deployment_class != "local":
        raise ProviderPolicyError(
            f"Deadlines above {DEFAULT_DEADLINE_SECONDS} s are only permitted for local providers")
    if not 0 < seconds <= MAX_LOCAL_DEADLINE_SECONDS:
        raise ValueError(f"Deadline must be between 1 and {MAX_LOCAL_DEADLINE_SECONDS} s")
    if seconds <= DEFAULT_DEADLINE_SECONDS:
        return config
    return ProviderConfig.model_validate(config.model_dump() | {"request_timeout_seconds": seconds})


def build_provider(config: ProviderConfig, policy: InferencePolicy,
                   env: Mapping[str, str]) -> LLMProvider:
    if config.deployment_class == "cloud" and policy != InferencePolicy.CLOUD_ALLOWED:
        raise ProviderPolicyError("LOCAL_ONLY policy forbids cloud inference; no fallback is attempted")
    if config.provider == "ollama":
        from .providers.ollama import OllamaProvider

        return OllamaProvider(config)
    if config.provider == "vllm":
        from .providers.vllm import VLLMProvider

        return VLLMProvider(config)
    if config.provider == "openai":
        from .providers.openai import OpenAIProvider

        return OpenAIProvider(config, env.get("OPENAI_API_KEY", ""))
    from .providers.anthropic import AnthropicProvider

    return AnthropicProvider(config, env.get("ANTHROPIC_API_KEY", ""))
