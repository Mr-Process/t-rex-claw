"""Public API contracts for the Syve agent runtime."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field, field_validator


class AgentIntent(str, Enum):
    """Supported specialist routes."""

    AUTO = "auto"
    MESSAGING = "messaging"
    CODE = "code"
    RESEARCH = "research"
    TASK = "task"


class MemoryInput(BaseModel):
    """A user-scoped memory item to persist for later retrieval."""

    content: str = Field(min_length=1, max_length=20_000)
    metadata: dict[str, str | int | float | bool] = Field(default_factory=dict)


class AgentRunRequest(BaseModel):
    """Validated request for a bounded agent run."""

    prompt: str = Field(min_length=1, max_length=100_000)
    intent: AgentIntent = AgentIntent.AUTO
    session_id: str = Field(default="default", min_length=1, max_length=128)
    memory: list[MemoryInput] = Field(default_factory=list, max_length=10)
    include_memory: bool = True

    @field_validator("prompt")
    @classmethod
    def reject_blank_prompt(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("prompt must not be blank")
        return value


class AgentRunResponse(BaseModel):
    """Structured, traceable output from a completed agent run."""

    run_id: str
    agent: AgentIntent
    model: str
    response: str
    latency_ms: int
    retrieved_memory_count: int = 0
    finish_reason: str = "stop"


class MemoryStatsResponse(BaseModel):
    """Memory store health and collection metrics."""

    status: str
    collection: str
    points_count: int | None = None
    detail: str | None = None
