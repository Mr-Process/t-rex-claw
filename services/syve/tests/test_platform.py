from __future__ import annotations

from pathlib import Path

import pytest

from core.config import Settings
from core.event_broker import EventBroker
from core.platform_service import PlatformService
from core.platform_store import PlatformStore
from core.schemas import AgentIntent, AgentRunRequest, AgentRunResponse


class StubRouter:
    async def execute(self, request: AgentRunRequest, model_override: str | None = None) -> AgentRunResponse:
        return AgentRunResponse(
            run_id="model-run",
            session_id=request.session_id,
            agent=AgentIntent.TASK,
            model=model_override or "test-model",
            response="completed safely",
            finish_reason="stop",
            latency_ms=1,
            retrieved_memory_count=0,
        )


def make_settings(database_path: Path) -> Settings:
    return Settings(
        environment="development",
        platform_database_path=str(database_path),
        memory_enabled=False,
        ollama_host="http://ollama:11434",
    )


def make_store(tmp_path: Path) -> PlatformStore:
    store = PlatformStore(str(tmp_path / "platform.db"))
    owner = store.ensure_user("owner", role="owner")
    store.seed_defaults(owner["id"], {"messaging": "chat", "research": "research", "task": "task"})
    return store


def test_hash_chained_ledger_detects_tampering(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    owner = store.ensure_user("owner")
    run = store.create_run(
        mission_id=None,
        profile_id="default-agent",
        session_id="test",
        request={"prompt": "hello"},
        selected_model="chat",
        created_by=owner["id"],
    )
    store.append_event(run["id"], "run.started", {"model": "chat"}, owner["id"])

    assert store.verify_run_ledger(run["id"])

    store._connection.execute(
        "UPDATE run_events SET payload_json = '{\"model\":\"tampered\"}' WHERE run_id = ? AND sequence = 2",
        (run["id"],),
    )
    assert not store.verify_run_ledger(run["id"])
    store.close()


@pytest.mark.asyncio
async def test_platform_run_is_durable_and_profile_scoped(tmp_path: Path) -> None:
    settings = make_settings(tmp_path / "platform.db")
    store = PlatformStore(settings.platform_database_path)
    service = PlatformService(store, EventBroker(), StubRouter(), settings)  # type: ignore[arg-type]

    run = await service.submit_run(
        request=AgentRunRequest(prompt="Plan a safe deployment", session_id="session-1"),
        profile_id="task-planner",
        mission_id=None,
        mission_title="Deployment plan",
        requested_capabilities=[],
    )

    assert run["status"] == "succeeded"
    assert run["session_id"] == "planning:session-1"
    assert store.verify_run_ledger(run["id"])
    assert [event["event_type"] for event in store.list_run_events(run["id"])] == [
        "run.queued",
        "run.planned",
        "run.started",
        "run.completed",
    ]
    store.close()


@pytest.mark.asyncio
async def test_risky_capability_requires_a_decision_before_execution(tmp_path: Path) -> None:
    settings = make_settings(tmp_path / "platform.db")
    store = PlatformStore(settings.platform_database_path)
    service = PlatformService(store, EventBroker(), StubRouter(), settings)  # type: ignore[arg-type]

    run = await service.submit_run(
        request=AgentRunRequest(prompt="Create a reusable release procedure", session_id="session-2"),
        profile_id="task-planner",
        mission_id=None,
        mission_title="Procedure",
        requested_capabilities=["skill.propose"],
    )
    assert run["status"] == "awaiting_approval"
    approval = store.list_approvals("pending")[0]

    completed = await service.resolve_approval(approval["id"], "approved", "Reviewed by owner")
    assert completed["status"] == "succeeded"
    assert store.verify_run_ledger(completed["id"])
    store.close()


def test_mission_control_routes_initialize_in_application_lifecycle(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    from main import app
    from main import settings as app_settings

    previous_path = app_settings.platform_database_path
    app_settings.platform_database_path = str(tmp_path / "app-platform.db")
    try:
        with TestClient(app) as client:
            profiles = client.get("/api/v1/platform/profiles")
            capabilities = client.get("/api/v1/platform/capabilities")
            room = client.post(
                "/api/v1/platform/rooms",
                json={"name": "release-room", "description": "Evidence for the release."},
            )
        assert profiles.status_code == 200
        assert {profile["id"] for profile in profiles.json()} >= {"default-agent", "research-reader", "task-planner"}
        assert capabilities.status_code == 200
        assert room.status_code == 201
    finally:
        app_settings.platform_database_path = previous_path


def test_channel_signature_verification_is_constant_time_compatible() -> None:
    import hashlib
    import hmac

    from core.channel_ingress import _verify_signature

    secret = "test-channel-secret"
    payload = b'{"external_subject":"operator","message":"hello"}'
    signature = "sha256=" + hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()

    assert _verify_signature(secret, payload, signature)
    assert not _verify_signature(secret, payload, "sha256=" + "0" * 64)
    assert not _verify_signature(secret, payload, None)


def test_paired_hmac_channel_ingress_creates_isolated_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib
    import hmac
    import json

    from fastapi.testclient import TestClient

    from main import app
    from main import settings as app_settings

    previous_path = app_settings.platform_database_path
    app_settings.platform_database_path = str(tmp_path / "ingress-platform.db")
    monkeypatch.setenv("TEST_CHANNEL_SIGNING_SECRET", "ingress-secret")
    try:
        with TestClient(app) as client:
            app.state.platform.agent_router = StubRouter()
            adapter_response = client.post(
                "/api/v1/platform/channels",
                json={
                    "name": "test-webhook",
                    "adapter_type": "webhook",
                    "config": {"signing_secret_env": "TEST_CHANNEL_SIGNING_SECRET"},
                },
            )
            assert adapter_response.status_code == 201
            adapter = adapter_response.json()
            assert client.post(f"/api/v1/platform/channels/{adapter['id']}/enable").status_code == 200
            identity_response = client.post(
                "/api/v1/platform/channels/identities",
                json={
                    "adapter_id": adapter["id"],
                    "external_subject": "operator-42",
                    "allowed_profile_id": "research-reader",
                    "session_scope": "per_channel_identity",
                },
            )
            assert identity_response.status_code == 201
            identity = identity_response.json()
            assert client.post(f"/api/v1/platform/channels/identities/{identity['id']}/activate").status_code == 200

            body = {"external_subject": "operator-42", "message": "Research this safely", "intent": "research"}
            raw_body = json.dumps(body, separators=(",", ":")).encode()
            signature = "sha256=" + hmac.new(b"ingress-secret", raw_body, hashlib.sha256).hexdigest()
            response = client.post(
                f"/api/v1/channel-ingress/{adapter['id']}/messages",
                content=raw_body,
                headers={"Content-Type": "application/json", "X-Trex-Signature": signature},
            )
        assert response.status_code == 202
        assert response.json()["status"] == "succeeded"
        assert response.json()["session_id"].startswith(f"research:channel:{adapter['id']}:")
    finally:
        app_settings.platform_database_path = previous_path


def test_skill_review_and_verified_capability_pack_governance(tmp_path: Path) -> None:
    import hashlib
    import json

    store = make_store(tmp_path)
    owner = store.ensure_user("owner")
    proposal = store.create_skill_proposal(
        {
            "profile_id": "task-planner",
            "name": "release-review",
            "description": "Review a planned release before operator approval.",
            "content": "Review the release scope, confirm evidence, and require an explicit owner decision.",
            "declared_capabilities": ["skill.propose"],
            "test_spec": {"must_include": "owner decision"},
        }
    )
    assert proposal["status"] == "pending_review"
    approved = store.decide_skill_proposal(proposal["id"], "approved", owner["id"], "Procedure reviewed.")
    assert approved["status"] == "approved"

    signed_manifest = {"publisher": "trexclaw", "capabilities": ["memory.search"]}
    digest = hashlib.sha256(json.dumps(signed_manifest, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    pack = store.stage_capability_pack(
        {
            "name": "research-basics",
            "version": "1.0.0",
            "manifest": {**signed_manifest, "integrity": {"sha256": digest}},
            "source": "local://research-basics",
        },
        owner["id"],
    )
    assert pack["verification_status"] == "verified"
    active = store.decide_capability_pack(pack["id"], "activate")
    assert active["activation_status"] == "active"
    store.close()


def test_ledger_rejects_oversized_event_payloads(tmp_path: Path) -> None:
    store = PlatformStore(str(tmp_path / "bounded-platform.db"), max_event_payload_chars=128)
    owner = store.ensure_user("owner", role="owner")
    store.seed_defaults(owner["id"], {"messaging": "chat", "research": "research", "task": "task"})
    run = store.create_run(
        mission_id=None,
        profile_id="default-agent",
        session_id="bounded",
        request={"prompt": "hello"},
        selected_model="chat",
        created_by=owner["id"],
    )

    with pytest.raises(ValueError, match="event payload exceeds configured maximum"):
        store.append_event(run["id"], "run.oversized", {"detail": "x" * 200}, owner["id"])
    store.close()
