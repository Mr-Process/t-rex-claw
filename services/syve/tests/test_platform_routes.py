import pytest
from fastapi import HTTPException

from core.platform_routes import _reject_inline_secrets, get_platform


class MockState:
    def __init__(self, platform=None):
        self.platform = platform


class MockApp:
    def __init__(self, state):
        self.state = state


class MockRequest:
    def __init__(self, app):
        self.app = app


def test_get_platform_success():
    mock_platform = object()
    app = MockApp(MockState(platform=mock_platform))
    request = MockRequest(app)

    assert get_platform(request) is mock_platform


def test_get_platform_missing():
    app = MockApp(MockState(platform=None))
    request = MockRequest(app)

    with pytest.raises(HTTPException) as exc:
        get_platform(request)

    assert exc.value.status_code == 503
    assert exc.value.detail == "platform is unavailable"


def test_reject_inline_secrets_success():
    _reject_inline_secrets({"normal_key": "normal_value", "my_secret_env": "ENV_VAR"})
    _reject_inline_secrets([{"normal_key": "normal_value"}])


def test_reject_inline_secrets_failure_dict():
    with pytest.raises(HTTPException) as exc:
        _reject_inline_secrets({"api_key": "super_secret"})
    assert exc.value.status_code == 422
    assert "must reference an environment variable" in exc.value.detail


def test_reject_inline_secrets_failure_list():
    with pytest.raises(HTTPException) as exc:
        _reject_inline_secrets([{"password": "mypassword"}])
    assert exc.value.status_code == 422
    assert "config[0].password" in exc.value.detail


def test_reject_inline_secrets_nested():
    with pytest.raises(HTTPException) as exc:
        _reject_inline_secrets({"nested": {"token": "my_token"}})
    assert exc.value.status_code == 422
    assert "config.nested.token" in exc.value.detail


from unittest.mock import AsyncMock, Mock

from fastapi import status

from core.platform_routes import (
    create_channel_adapter,
    decide_capability_pack,
    not_found,
    stage_capability_pack,
)
from core.platform_schemas import (
    CapabilityPackStage,
    ChannelAdapterCreate,
    MissionRunRequest,
)


class MockPlatformStore:
    def __init__(self):
        self.create_channel_adapter = Mock()
        self.stage_capability_pack = Mock()
        self.decide_capability_pack = Mock()
        self.get_run = Mock()
        self.create_external_identity = Mock()
        self.set_external_identity_status = Mock()


class MockPlatformService:
    def __init__(self):
        self.store = MockPlatformStore()
        self.owner_id = "test-owner"


@pytest.mark.asyncio
async def test_create_channel_adapter_success():
    platform = MockPlatformService()
    platform.store.create_channel_adapter.return_value = {"id": "adapter_id"}
    payload = ChannelAdapterCreate(
        name="test-adapter",
        adapter_type="slack",
        config={"slack_token_env": "SLACK_TOKEN"},
    )

    result = await create_channel_adapter(payload, platform)
    assert result == {"id": "adapter_id"}
    platform.store.create_channel_adapter.assert_called_once()


@pytest.mark.asyncio
async def test_create_channel_adapter_unique_conflict():
    platform = MockPlatformService()
    platform.store.create_channel_adapter.side_effect = Exception(
        "UNIQUE constraint failed"
    )
    payload = ChannelAdapterCreate(
        name="conflict-adapter", adapter_type="slack", config={}
    )

    with pytest.raises(HTTPException) as exc:
        await create_channel_adapter(payload, platform)

    assert exc.value.status_code == status.HTTP_409_CONFLICT
    assert exc.value.detail == "channel adapter name already exists"


@pytest.mark.asyncio
async def test_stage_capability_pack_invalid_manifest():
    platform = MockPlatformService()
    payload = CapabilityPackStage(
        name="test-pack",
        version="1.0.0",
        source="local",
        manifest={"publisher": "test"},  # Missing capabilities
    )

    with pytest.raises(HTTPException) as exc:
        await stage_capability_pack(payload, platform)

    assert exc.value.status_code == 422
    assert (
        "manifest must declare a publisher and a capabilities list" in exc.value.detail
    )


@pytest.mark.asyncio
async def test_decide_capability_pack_permission_error():
    platform = MockPlatformService()
    platform.store.decide_capability_pack.side_effect = PermissionError(
        "Not authorized"
    )

    from core.platform_schemas import CapabilityPackDecision

    payload = CapabilityPackDecision(decision="activate")

    with pytest.raises(HTTPException) as exc:
        await decide_capability_pack("pack-id", payload, platform)

    assert exc.value.status_code == status.HTTP_409_CONFLICT
    assert exc.value.detail == "Not authorized"


def test_not_found_helper():
    exc = not_found(KeyError("missing_id"))
    assert exc.status_code == 404
    assert "missing_id" in exc.detail


@pytest.mark.asyncio
async def test_upsert_profile_unknown_capability():
    from core.platform_routes import upsert_profile
    from core.platform_schemas import AgentProfileCreate

    platform = MockPlatformService()
    platform.store.list_capabilities = Mock(return_value=[{"id": "known_cap"}])

    payload = AgentProfileCreate(
        id="new-profile",
        name="New Profile",
        description="A profile",
        model="my-model",
        allowed_capabilities=["unknown_cap"],
    )

    with pytest.raises(HTTPException) as exc:
        await upsert_profile(payload, platform)

    assert exc.value.status_code == 422
    assert "unknown capability IDs: unknown_cap" in exc.value.detail


@pytest.mark.asyncio
async def test_stage_capability_pack_no_publisher():
    platform = MockPlatformService()
    payload = CapabilityPackStage(
        name="test-pack",
        version="1.0.0",
        source="local",
        manifest={"capabilities": ["cap1"]},  # Missing publisher
    )

    with pytest.raises(HTTPException) as exc:
        await stage_capability_pack(payload, platform)

    assert exc.value.status_code == 422
    assert (
        "manifest must declare a publisher and a capabilities list" in exc.value.detail
    )


def test_reject_inline_secrets_ignores_valid_env():
    # Verify that env/env_var suffixes are valid
    _reject_inline_secrets({"my_token_env": "123"})
    _reject_inline_secrets({"api_key_env_var": "val"})


@pytest.mark.asyncio
async def test_get_runs_stream_not_found():
    from core.platform_routes import stream_run_events

    platform = MockPlatformService()
    platform.store.get_run.side_effect = KeyError("missing")
    request = MockRequest(MockApp(MockState()))

    with pytest.raises(HTTPException) as exc:
        await stream_run_events("missing_run", request, platform)

    assert exc.value.status_code == 404
    assert "missing" in exc.value.detail


@pytest.mark.asyncio
async def test_create_external_identity_success():
    from core.platform_routes import create_external_identity
    from core.platform_schemas import ExternalIdentityCreate

    platform = MockPlatformService()
    platform.store.create_external_identity.return_value = {"id": "ident-1"}

    payload = ExternalIdentityCreate(
        adapter_id="adapter-1",
        external_subject="operator",
        allowed_profile_id="test-profile",
        session_scope="per_channel_identity",
    )

    result = await create_external_identity(payload, platform)
    assert result == {"id": "ident-1"}


@pytest.mark.asyncio
async def test_activate_external_identity_not_found():
    from core.platform_routes import activate_external_identity

    platform = MockPlatformService()
    platform.store.set_external_identity_status.side_effect = KeyError("ident-1")

    with pytest.raises(HTTPException) as exc:
        await activate_external_identity("ident-1", platform)

    assert exc.value.status_code == 404
    assert "ident-1" in exc.value.detail


@pytest.mark.asyncio
async def test_decide_approval_conflict():
    from core.platform_routes import decide_approval
    from core.platform_schemas import ApprovalDecision

    platform = MockPlatformService()
    platform.resolve_approval = AsyncMock(
        side_effect=ValueError("Invalid state for approval")
    )

    payload = ApprovalDecision(decision="approved", reason="Looks good")

    with pytest.raises(HTTPException) as exc:
        await decide_approval("approval-1", payload, platform)

    assert exc.value.status_code == 409
    assert exc.value.detail == "Invalid state for approval"


@pytest.mark.asyncio
async def test_create_run_conflict():
    from core.platform_routes import create_run

    platform = MockPlatformService()
    platform.submit_run = AsyncMock(side_effect=ValueError("Invalid run state"))

    payload = MissionRunRequest(
        prompt="Test prompt",
        session_id="test-session",
        mission_id="mission-1",
        mission_title="Test Mission",
        profile_id="test-profile",
        requested_capabilities=[],
    )

    with pytest.raises(HTTPException) as exc:
        await create_run(payload, platform)

    assert exc.value.status_code == 422
    assert exc.value.detail == "Invalid run state"
