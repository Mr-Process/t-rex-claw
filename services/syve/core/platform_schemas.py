"""Typed contracts for the T-Rex Claw Mission Control platform."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from core.schemas import AgentIntent, AgentRunRequest

Role = Literal["owner", "operator", "viewer", "agent"]
RiskClass = Literal["read", "write", "privileged"]
RunStatus = Literal[
    "queued",
    "planning",
    "running",
    "awaiting_approval",
    "succeeded",
    "failed",
    "cancelled",
]


class MissionCreate(BaseModel):
    title: str = Field(min_length=3, max_length=160)
    goal: str = Field(min_length=1, max_length=12_000)

    @field_validator("title", "goal")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("value must not be blank")
        return value


class MissionResponse(BaseModel):
    id: str
    title: str
    goal: str
    status: str
    created_by: str
    room_id: str | None
    created_at: datetime
    updated_at: datetime


class MissionRunRequest(AgentRunRequest):
    """Agent invocation bound to a durable mission and policy profile."""

    mission_id: str | None = None
    mission_title: str | None = Field(default=None, min_length=3, max_length=160)
    profile_id: str = "default-agent"
    requested_capabilities: list[str] = Field(default_factory=list, max_length=20)
    intent: AgentIntent = AgentIntent.AUTO


class RunResponse(BaseModel):
    id: str
    mission_id: str | None
    profile_id: str
    session_id: str
    status: RunStatus
    selected_model: str
    result: dict[str, Any] | None
    error_code: str | None
    started_at: datetime | None
    completed_at: datetime | None
    created_by: str
    created_at: datetime
    updated_at: datetime


class RunEventResponse(BaseModel):
    id: str
    run_id: str
    sequence: int
    event_type: str
    actor_id: str | None
    payload: dict[str, Any]
    previous_hash: str | None
    event_hash: str
    created_at: datetime


class LedgerIntegrityResponse(BaseModel):
    run_id: str
    valid: bool
    event_count: int


class CapabilityCreate(BaseModel):
    id: str = Field(pattern=r"^[a-z][a-z0-9_.-]{2,79}$")
    name: str = Field(min_length=3, max_length=100)
    description: str = Field(min_length=3, max_length=500)
    risk_class: RiskClass
    input_schema: dict[str, Any] = Field(default_factory=dict)
    output_schema: dict[str, Any] = Field(default_factory=dict)
    timeout_seconds: int = Field(default=30, ge=1, le=600)
    idempotent: bool = False
    requires_approval: bool = False


class CapabilityResponse(CapabilityCreate):
    enabled: bool
    created_at: datetime
    updated_at: datetime


class AgentProfileCreate(BaseModel):
    id: str = Field(pattern=r"^[a-z][a-z0-9-]{2,79}$")
    name: str = Field(min_length=3, max_length=100)
    description: str = Field(min_length=3, max_length=500)
    model: str = Field(min_length=1, max_length=200)
    allowed_capabilities: list[str] = Field(default_factory=list, max_length=50)
    memory_namespace: str = Field(default="default", min_length=1, max_length=100)
    execution_profile: Literal["local", "isolated", "read_only"] = "read_only"
    max_iterations: int = Field(default=4, ge=1, le=50)
    max_concurrent_runs: int = Field(default=1, ge=1, le=16)
    approval_policy: dict[str, RiskClass] = Field(default_factory=dict)


class AgentProfileResponse(AgentProfileCreate):
    enabled: bool
    created_at: datetime
    updated_at: datetime


class ApprovalRequestCreate(BaseModel):
    capability_id: str
    requested_payload: dict[str, Any] = Field(default_factory=dict)
    reason: str = Field(min_length=3, max_length=1_000)
    expires_in_minutes: int | None = Field(default=None, ge=1, le=1_440)


class ApprovalDecision(BaseModel):
    decision: Literal["approved", "rejected", "cancelled"]
    reason: str = Field(min_length=3, max_length=1_000)


class ApprovalResponse(BaseModel):
    id: str
    run_id: str
    capability_id: str
    requested_by: str
    requested_payload: dict[str, Any]
    reason: str
    risk_class: RiskClass
    status: Literal["pending", "approved", "rejected", "expired", "cancelled"]
    expires_at: datetime
    decided_by: str | None
    decision_reason: str | None
    decided_at: datetime | None
    created_at: datetime


class SkillProposalCreate(BaseModel):
    profile_id: str
    source_run_id: str | None = None
    name: str = Field(pattern=r"^[a-z][a-z0-9-]{2,79}$")
    description: str = Field(min_length=3, max_length=500)
    content: str = Field(min_length=20, max_length=40_000)
    declared_capabilities: list[str] = Field(default_factory=list, max_length=50)
    test_spec: dict[str, Any] = Field(default_factory=dict)


class SkillProposalDecision(BaseModel):
    decision: Literal["approved", "rejected", "retired"]
    reason: str = Field(min_length=3, max_length=1_000)


class SkillProposalResponse(BaseModel):
    id: str
    profile_id: str
    source_run_id: str | None
    name: str
    description: str
    content: str
    declared_capabilities: list[str]
    test_spec: dict[str, Any]
    status: Literal["draft", "pending_review", "approved", "rejected", "retired"]
    version: int
    reviewed_by: str | None
    review_reason: str | None
    created_at: datetime
    updated_at: datetime


class EvaluationSuiteCreate(BaseModel):
    name: str = Field(min_length=3, max_length=100)
    description: str = Field(min_length=3, max_length=1_000)
    profile_id: str | None = None


class EvaluationCaseCreate(BaseModel):
    name: str = Field(min_length=3, max_length=160)
    input: dict[str, Any]
    expected: dict[str, Any]
    assertions: dict[str, Any] = Field(default_factory=dict)


class ChannelAdapterCreate(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9-]{2,79}$")
    adapter_type: Literal["webhook", "telegram", "slack", "discord"]
    config: dict[str, Any] = Field(default_factory=dict)


class ExternalIdentityCreate(BaseModel):
    adapter_id: str
    external_subject: str = Field(min_length=1, max_length=256)
    user_id: str | None = None
    allowed_profile_id: str | None = None
    session_scope: Literal["per_identity", "per_channel_identity"] = (
        "per_channel_identity"
    )


class RoomCreate(BaseModel):
    name: str = Field(min_length=3, max_length=100)
    description: str = Field(min_length=3, max_length=500)
    mission_id: str | None = None


class ArtifactCreate(BaseModel):
    run_id: str | None = None
    artifact_type: Literal["note", "source", "plan", "result", "patch", "evaluation"]
    title: str = Field(min_length=3, max_length=200)
    content: dict[str, Any] = Field(default_factory=dict)
    source_url: str | None = Field(default=None, max_length=2_000)


class CapabilityPackStage(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9-]{2,79}$")
    version: str = Field(pattern=r"^[0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.-]+)?$")
    manifest: dict[str, Any]
    source: str = Field(min_length=3, max_length=2_000)


class CapabilityPackDecision(BaseModel):
    decision: Literal["activate", "disable", "rollback"]
