"""An offline, fixture-backed test provider. It does not interpret natural language."""

import json
from pathlib import Path

from ..base import HealthStatus, LLMRequest, LLMResponse, ModelCapabilities, ProviderError


class ScriptedProvider:
    provider_id = "scripted-offline"
    model_id = "fixture-v1"
    deployment_class = "local"
    capabilities = ModelCapabilities(tool_calling=True, structured_output=True)

    def __init__(self, responses: list[LLMResponse]):
        self._responses = responses
        self.calls = 0
        self.requests: list[LLMRequest] = []

    @classmethod
    def from_fixture(cls, path: Path) -> "ScriptedProvider":
        payload = json.loads(path.read_bytes())
        if not isinstance(payload, list):
            raise ValueError("scripted provider fixture must contain a response list")
        return cls([LLMResponse.model_validate(response) for response in payload])

    async def generate(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        if self.calls >= len(self._responses):
            raise ProviderError("Scripted provider has no response for this turn")
        response = self._responses[self.calls]
        self.calls += 1
        return response

    async def health_check(self) -> HealthStatus:
        return HealthStatus(available=True, message="Offline scripted provider is ready")
