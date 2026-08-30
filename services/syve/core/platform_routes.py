"""Authenticated HTTP routes for Mission Control's durable platform APIs."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse

from core.event_broker import broker
from core.platform_schemas import (
    AgentProfileCreate,
    AgentProfileResponse,
    ApprovalDecision,
    ApprovalResponse,
    ArtifactCreate,
    CapabilityCreate,
    CapabilityPackDecision,
    CapabilityPackStage,
    CapabilityResponse,
    ChannelAdapterCreate,
    EvaluationCaseCreate,
    EvaluationSuiteCreate,
    ExternalIdentityCreate,
    LedgerIntegrityResponse,
    MissionCreate,
    MissionResponse,
    MissionRunRequest,
    RoomCreate,
    RunEventResponse,
    RunResponse,
    SkillProposalCreate,
    SkillProposalDecision,
    SkillProposalResponse,
)
from core.platform_service import PlatformService

router = APIRouter(prefix="/platform", tags=["mission-control"])


def get_platform(request: Request) -> PlatformService:
    service = getattr(request.app.state, "platform", None)
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="platform is unavailable",
        )
    return service


PlatformDependency = Annotated[PlatformService, Depends(get_platform)]


def not_found(error: KeyError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error))


@router.get("/missions", response_model=list[MissionResponse])
async def list_missions(platform: PlatformDependency) -> list[dict[str, object]]:
    return platform.store.list_missions()


@router.post(
    "/missions", response_model=MissionResponse, status_code=status.HTTP_201_CREATED
)
async def create_mission(
    payload: MissionCreate, platform: PlatformDependency
) -> dict[str, object]:
    return platform.store.create_mission(payload.title, payload.goal, platform.owner_id)


@router.get("/profiles", response_model=list[AgentProfileResponse])
async def list_profiles(platform: PlatformDependency) -> list[dict[str, object]]:
    return platform.store.list_profiles()


@router.post(
    "/profiles",
    response_model=AgentProfileResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upsert_profile(
    payload: AgentProfileCreate, platform: PlatformDependency
) -> dict[str, object]:
    unknown_capabilities = {
        capability_id
        for capability_id in payload.allowed_capabilities
        if capability_id
        not in {item["id"] for item in platform.store.list_capabilities()}
    }
    if unknown_capabilities:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"unknown capability IDs: {', '.join(sorted(unknown_capabilities))}",
        )
    return platform.store.upsert_profile(payload.model_dump(mode="json"))


@router.get("/capabilities", response_model=list[CapabilityResponse])
async def list_capabilities(platform: PlatformDependency) -> list[dict[str, object]]:
    return platform.store.list_capabilities()


@router.post(
    "/capabilities",
    response_model=CapabilityResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upsert_capability(
    payload: CapabilityCreate, platform: PlatformDependency
) -> dict[str, object]:
    return platform.store.upsert_capability(payload.model_dump(mode="json"))


@router.post("/runs", response_model=RunResponse, status_code=status.HTTP_202_ACCEPTED)
async def create_run(
    payload: MissionRunRequest, platform: PlatformDependency
) -> dict[str, object]:
    try:
        return await platform.submit_run(
            request=payload,
            profile_id=payload.profile_id,
            mission_id=payload.mission_id,
            mission_title=payload.mission_title,
            requested_capabilities=payload.requested_capabilities,
        )
    except KeyError as exc:
        raise not_found(exc) from exc
    except (PermissionError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc


@router.get("/runs/{run_id}", response_model=RunResponse)
async def get_run(run_id: str, platform: PlatformDependency) -> dict[str, object]:
    try:
        return platform.store.get_run(run_id)
    except KeyError as exc:
        raise not_found(exc) from exc


@router.post(
    "/runs/{run_id}/replay",
    response_model=RunResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def replay_run(run_id: str, platform: PlatformDependency) -> dict[str, object]:
    try:
        return await platform.replay_run(run_id)
    except KeyError as exc:
        raise not_found(exc) from exc
    except (PermissionError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc


@router.get("/runs/{run_id}/events", response_model=list[RunEventResponse])
async def list_run_events(
    run_id: str, platform: PlatformDependency, after_sequence: int = 0
) -> list[dict[str, object]]:
    try:
        platform.store.get_run(run_id)
    except KeyError as exc:
        raise not_found(exc) from exc
    return platform.store.list_run_events(run_id, after_sequence)


@router.get("/runs/{run_id}/integrity", response_model=LedgerIntegrityResponse)
async def verify_run_ledger(
    run_id: str, platform: PlatformDependency
) -> dict[str, object]:
    try:
        events = platform.store.list_run_events(run_id)
        return {
            "run_id": run_id,
            "valid": platform.store.verify_run_ledger(run_id),
            "event_count": len(events),
        }
    except KeyError as exc:
        raise not_found(exc) from exc


@router.get("/runs/{run_id}/stream")
async def stream_run_events(
    run_id: str, request: Request, platform: PlatformDependency
) -> StreamingResponse:
    try:
        platform.store.get_run(run_id)
    except KeyError as exc:
        raise not_found(exc) from exc

    after_sequence = int(request.query_params.get("after_sequence", "0"))

    async def stream() -> AsyncIterator[str]:
        for event in platform.store.list_run_events(run_id, after_sequence):
            yield f"id: {event['sequence']}\nevent: {event['event_type']}\ndata: {json.dumps(event)}\n\n"
        async for event in broker.subscribe(run_id):
            if await request.is_disconnected():
                break
            yield f"id: {event['sequence']}\nevent: {event['event_type']}\ndata: {json.dumps(event)}\n\n"
            await asyncio.sleep(0)

    return StreamingResponse(stream(), media_type="text/event-stream")


def _reject_inline_secrets(value: object, path: str = "config") -> None:
    if isinstance(value, dict):
        for key, nested in value.items():
            normalized = key.lower()
            if (
                any(
                    token in normalized
                    for token in ("secret", "token", "password", "api_key")
                )
                and not normalized.endswith(("_env", "_env_var"))
                and isinstance(nested, str)
                and nested.strip()
            ):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"{path}.{key} must reference an environment variable rather than contain a secret",
                )
            _reject_inline_secrets(nested, f"{path}.{key}")
    elif isinstance(value, list):
        for index, nested in enumerate(value):
            _reject_inline_secrets(nested, f"{path}[{index}]")


@router.get("/channels")
async def list_channel_adapters(
    platform: PlatformDependency,
) -> list[dict[str, object]]:
    return platform.store.list_channel_adapters()


@router.post("/channels", status_code=status.HTTP_201_CREATED)
async def create_channel_adapter(
    payload: ChannelAdapterCreate, platform: PlatformDependency
) -> dict[str, object]:
    _reject_inline_secrets(payload.config)
    try:
        return platform.store.create_channel_adapter(payload.model_dump(mode="json"))
    except Exception as exc:
        if "UNIQUE" in str(exc):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="channel adapter name already exists",
            ) from exc
        raise


@router.post("/channels/{adapter_id}/enable")
async def enable_channel_adapter(
    adapter_id: str, platform: PlatformDependency
) -> dict[str, object]:
    try:
        return platform.store.set_channel_adapter_enabled(adapter_id, True)
    except KeyError as exc:
        raise not_found(exc) from exc


@router.post("/channels/{adapter_id}/disable")
async def disable_channel_adapter(
    adapter_id: str, platform: PlatformDependency
) -> dict[str, object]:
    try:
        return platform.store.set_channel_adapter_enabled(adapter_id, False)
    except KeyError as exc:
        raise not_found(exc) from exc


@router.post("/channels/identities", status_code=status.HTTP_201_CREATED)
async def create_external_identity(
    payload: ExternalIdentityCreate, platform: PlatformDependency
) -> dict[str, object]:
    try:
        return platform.store.create_external_identity(payload.model_dump(mode="json"))
    except KeyError as exc:
        raise not_found(exc) from exc


@router.post("/channels/identities/{identity_id}/activate")
async def activate_external_identity(
    identity_id: str, platform: PlatformDependency
) -> dict[str, object]:
    try:
        return platform.store.set_external_identity_status(identity_id, "active")
    except KeyError as exc:
        raise not_found(exc) from exc


@router.get("/rooms")
async def list_rooms(platform: PlatformDependency) -> list[dict[str, object]]:
    return platform.store.list_rooms()


@router.post("/rooms", status_code=status.HTTP_201_CREATED)
async def create_room(
    payload: RoomCreate, platform: PlatformDependency
) -> dict[str, object]:
    return platform.store.create_room(
        payload.model_dump(mode="json"), platform.owner_id
    )


@router.get("/rooms/{room_id}/artifacts")
async def list_room_artifacts(
    room_id: str, platform: PlatformDependency
) -> list[dict[str, object]]:
    return platform.store.list_room_artifacts(room_id)


@router.post("/rooms/{room_id}/artifacts", status_code=status.HTTP_201_CREATED)
async def create_artifact(
    room_id: str, payload: ArtifactCreate, platform: PlatformDependency
) -> dict[str, object]:
    try:
        return platform.store.create_artifact(
            room_id, payload.model_dump(mode="json"), platform.owner_id
        )
    except KeyError as exc:
        raise not_found(exc) from exc


@router.get("/capability-packs")
async def list_capability_packs(
    platform: PlatformDependency,
) -> list[dict[str, object]]:
    return platform.store.list_capability_packs()


@router.post("/capability-packs", status_code=status.HTTP_201_CREATED)
async def stage_capability_pack(
    payload: CapabilityPackStage, platform: PlatformDependency
) -> dict[str, object]:
    manifest = payload.manifest
    if not isinstance(manifest.get("capabilities"), list) or not manifest.get(
        "publisher"
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="manifest must declare a publisher and a capabilities list",
        )
    return platform.store.stage_capability_pack(
        payload.model_dump(mode="json"), platform.owner_id
    )


@router.post("/capability-packs/{pack_id}/decision")
async def decide_capability_pack(
    pack_id: str, payload: CapabilityPackDecision, platform: PlatformDependency
) -> dict[str, object]:
    try:
        return platform.store.decide_capability_pack(pack_id, payload.decision)
    except KeyError as exc:
        raise not_found(exc) from exc
    except PermissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc


@router.get("/skills", response_model=list[SkillProposalResponse])
async def list_skill_proposals(
    platform: PlatformDependency, status_filter: str | None = None
) -> list[dict[str, object]]:
    return platform.store.list_skill_proposals(status_filter)


@router.post(
    "/skills", response_model=SkillProposalResponse, status_code=status.HTTP_201_CREATED
)
async def create_skill_proposal(
    payload: SkillProposalCreate, platform: PlatformDependency
) -> dict[str, object]:
    try:
        profile = platform.store.get_profile(payload.profile_id)
    except KeyError as exc:
        raise not_found(exc) from exc
    disallowed = set(payload.declared_capabilities) - set(
        profile["allowed_capabilities"]
    )
    if disallowed:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"proposal declares capabilities not allowed by its profile: {', '.join(sorted(disallowed))}",
        )
    return platform.store.create_skill_proposal(payload.model_dump(mode="json"))


@router.post("/skills/{proposal_id}/decision", response_model=SkillProposalResponse)
async def decide_skill_proposal(
    proposal_id: str, payload: SkillProposalDecision, platform: PlatformDependency
) -> dict[str, object]:
    try:
        return platform.store.decide_skill_proposal(
            proposal_id, payload.decision, platform.owner_id, payload.reason
        )
    except KeyError as exc:
        raise not_found(exc) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc


@router.get("/evaluations")
async def list_evaluation_suites(
    platform: PlatformDependency,
) -> list[dict[str, object]]:
    return platform.store.list_evaluation_suites()


@router.post("/evaluations", status_code=status.HTTP_201_CREATED)
async def create_evaluation_suite(
    payload: EvaluationSuiteCreate, platform: PlatformDependency
) -> dict[str, object]:
    return platform.store.create_evaluation_suite(payload.model_dump(mode="json"))


@router.get("/evaluations/{suite_id}/cases")
async def list_evaluation_cases(
    suite_id: str, platform: PlatformDependency
) -> list[dict[str, object]]:
    return platform.store.list_evaluation_cases(suite_id)


@router.post("/evaluations/{suite_id}/cases", status_code=status.HTTP_201_CREATED)
async def create_evaluation_case(
    suite_id: str, payload: EvaluationCaseCreate, platform: PlatformDependency
) -> dict[str, object]:
    try:
        return platform.store.create_evaluation_case(
            suite_id, payload.model_dump(mode="json")
        )
    except KeyError as exc:
        raise not_found(exc) from exc


@router.post("/evaluations/{suite_id}/run", status_code=status.HTTP_202_ACCEPTED)
async def run_evaluation_suite(
    suite_id: str, platform: PlatformDependency
) -> list[dict[str, object]]:
    try:
        return await platform.run_evaluation_suite(suite_id)
    except KeyError as exc:
        raise not_found(exc) from exc


@router.get("/approvals", response_model=list[ApprovalResponse])
async def list_approvals(
    platform: PlatformDependency, status_filter: str | None = None
) -> list[dict[str, object]]:
    return platform.store.list_approvals(status_filter)


@router.post("/approvals/{approval_id}/decision", response_model=RunResponse)
async def decide_approval(
    approval_id: str, payload: ApprovalDecision, platform: PlatformDependency
) -> dict[str, object]:
    try:
        return await platform.resolve_approval(
            approval_id, payload.decision, payload.reason
        )
    except KeyError as exc:
        raise not_found(exc) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
