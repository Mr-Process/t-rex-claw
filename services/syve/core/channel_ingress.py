"""Public-but-authenticated ingress for explicitly enabled channel adapters."""

from __future__ import annotations

import hashlib
import hmac
import os
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field

from core.platform_service import PlatformService
from core.schemas import AgentIntent, AgentRunRequest

router = APIRouter(prefix="/api/v1/channel-ingress", tags=["channel-ingress"])


class InboundChannelMessage(BaseModel):
    """Normalized envelope accepted from an adapter-specific gateway."""

    external_subject: str = Field(min_length=1, max_length=256)
    message: str = Field(min_length=1, max_length=12_000)
    thread_id: str | None = Field(default=None, max_length=256)
    intent: AgentIntent = AgentIntent.AUTO


def get_platform(request: Request) -> PlatformService:
    service = getattr(request.app.state, "platform", None)
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="platform is unavailable",
        )
    return service


PlatformDependency = Annotated[PlatformService, Depends(get_platform)]


def _verify_signature(secret: str, payload: bytes, signature: str | None) -> bool:
    if not signature or not signature.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.removeprefix("sha256="))


@router.post("/{adapter_id}/messages", status_code=status.HTTP_202_ACCEPTED)
async def receive_channel_message(
    adapter_id: str,
    payload: InboundChannelMessage,
    request: Request,
    platform: PlatformDependency,
    x_trex_signature: Annotated[str | None, Header()] = None,
) -> dict[str, object]:
    """Accept a pre-normalized webhook only after HMAC and identity pairing checks."""

    try:
        adapter = platform.store.get_channel_adapter(adapter_id)
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    if not adapter["enabled"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="channel adapter is disabled"
        )

    secret_env = adapter["config"].get("signing_secret_env")
    if not isinstance(secret_env, str) or not secret_env:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="channel adapter has no configured signing secret environment reference",
        )
    secret = os.getenv(secret_env)
    raw_body = await request.body()
    if not secret or not _verify_signature(secret, raw_body, x_trex_signature):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid channel signature"
        )

    identity = platform.store.resolve_external_identity(
        adapter_id, payload.external_subject
    )
    if identity is None or not identity["allowed_profile_id"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="external identity is not paired to an agent profile",
        )

    subject_hash = hashlib.sha256(payload.external_subject.encode()).hexdigest()[:20]
    actor = platform.store.ensure_user(
        f"channel-{adapter_id[:8]}-{subject_hash}", role="agent"
    )
    session_scope = (
        "channel" if identity["session_scope"] == "per_channel_identity" else "identity"
    )
    session_id = f"{session_scope}:{adapter_id}:{subject_hash}"
    if payload.thread_id:
        session_id = f"{session_id}:{payload.thread_id}"

    try:
        run = await platform.submit_run(
            request=AgentRunRequest(
                prompt=payload.message, session_id=session_id, intent=payload.intent
            ),
            profile_id=identity["allowed_profile_id"],
            mission_id=None,
            mission_title=f"Inbound {adapter['name']} message",
            requested_capabilities=[],
            created_by=actor["id"],
        )
    except (KeyError, PermissionError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    return {
        "run_id": run["id"],
        "status": run["status"],
        "session_id": run["session_id"],
    }
