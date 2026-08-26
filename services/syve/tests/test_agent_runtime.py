from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from core.agents import MultiAgentRouter
from core.config import Settings
from core.memory import RetrievedMemory
from core.schemas import AgentIntent, AgentRunRequest


class FakeMemory:
    async def add(self, session_id: str, item: object) -> str:
        return "memory-id"

    async def search(self, session_id: str, query: str) -> list[RetrievedMemory]:
        return [RetrievedMemory(content="User prefers concise answers.", score=0.9, metadata={})]


def make_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "environment": "development",
        "memory_enabled": True,
        "max_concurrent_runs": 1,
        "ollama_host": "http://ollama:11434",
    }
    values.update(overrides)
    return Settings(**values)


def test_router_uses_explicit_intent_over_keyword_heuristics() -> None:
    router = MultiAgentRouter(settings=make_settings(), memory_store=FakeMemory())

    agent = router.route("please debug this Docker error", AgentIntent.RESEARCH)

    assert agent.intent is AgentIntent.RESEARCH


def test_router_selects_code_specialist_for_code_prompt() -> None:
    router = MultiAgentRouter(settings=make_settings(), memory_store=FakeMemory())

    agent = router.route("debug this Python function", AgentIntent.AUTO)

    assert agent.intent is AgentIntent.CODE


@pytest.mark.asyncio
async def test_agent_run_returns_traceable_response_and_untrusted_memory_context() -> None:
    router = MultiAgentRouter(settings=make_settings(), memory_store=FakeMemory())
    router._generate = AsyncMock(return_value=("A bounded answer", "stop"))  # type: ignore[method-assign]

    result = await router.execute(
        AgentRunRequest(prompt="Help plan the release", session_id="release-42")
    )

    assert result.agent is AgentIntent.TASK
    assert result.response == "A bounded answer"
    assert result.retrieved_memory_count == 1
    generated_prompt = router._generate.await_args.args[1]  # type: ignore[attr-defined]
    assert "untrusted reference material" in generated_prompt
    assert "User prefers concise answers." in generated_prompt


def test_production_requires_an_api_key() -> None:
    with pytest.raises(ValidationError, match="API_KEY must be set"):
        Settings(environment="production")


def test_liveness_endpoint_does_not_require_model_or_memory() -> None:
    from main import app

    client = TestClient(app)
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


def test_protected_endpoint_requires_bearer_key_when_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    from core import security
    from main import app

    secret = "a" * 32
    monkeypatch.setattr(security, "settings", Settings(api_key=secret))
    client = TestClient(app)

    assert client.get("/api/v1/agents").status_code == 401
    authorized = client.get("/api/v1/agents", headers={"Authorization": f"Bearer {secret}"})
    assert authorized.status_code == 200
    assert len(authorized.json()["agents"]) == 4
