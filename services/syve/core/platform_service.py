"""Mission Control orchestration over the durable platform ledger."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from core.agents import ModelUnavailableError, MultiAgentRouter
from core.config import Settings
from core.event_broker import EventBroker
from core.platform_store import PlatformStore
from core.schemas import AgentRunRequest


class PlatformService:
    """Coordinate policy-checked agent runs and their canonical event history."""

    def __init__(
        self,
        store: PlatformStore,
        broker: EventBroker,
        agent_router: MultiAgentRouter,
        settings: Settings,
    ) -> None:
        self.store = store
        self.broker = broker
        self.agent_router = agent_router
        self.settings = settings
        self.owner = self.store.ensure_user("bootstrap-owner", role="owner")
        self.store.seed_defaults(
            self.owner["id"],
            {
                "messaging": settings.messaging_model,
                "research": settings.research_model,
                "task": settings.task_model,
            },
        )

    @property
    def owner_id(self) -> str:
        return str(self.owner["id"])

    async def emit(
        self,
        run_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
        actor_id: str | None = None,
    ) -> dict[str, Any]:
        """Persist first, then notify connected clients of a new run event."""

        event = self.store.append_event(run_id, event_type, payload, actor_id)
        await self.broker.publish(event)
        return event

    async def submit_run(
        self,
        *,
        request: AgentRunRequest,
        profile_id: str,
        mission_id: str | None,
        mission_title: str | None,
        requested_capabilities: list[str],
        created_by: str | None = None,
    ) -> dict[str, Any]:
        """Create and run a mission request, pausing before unapproved capabilities."""

        actor_id = created_by or self.owner_id
        profile = self.store.get_profile(profile_id)
        if not profile["enabled"]:
            raise ValueError(f"agent profile {profile_id} is disabled")
        if "model.generate" not in profile["allowed_capabilities"]:
            raise PermissionError(
                f"agent profile {profile_id} cannot generate model output"
            )

        if mission_id is None and mission_title:
            mission = self.store.create_mission(mission_title, request.prompt, actor_id)
            mission_id = str(mission["id"])
        if mission_id is not None:
            missions = {mission["id"] for mission in self.store.list_missions()}
            if mission_id not in missions:
                raise KeyError(f"mission {mission_id} does not exist")

        capabilities = self.store.get_capabilities(requested_capabilities)
        for capability_id in requested_capabilities:
            capability = capabilities[capability_id]
            if not capability["enabled"]:
                raise PermissionError(f"capability {capability_id} is disabled")
            if capability_id not in profile["allowed_capabilities"]:
                raise PermissionError(
                    f"agent profile {profile_id} is not allowed to request capability {capability_id}"
                )

        run = self.store.create_run(
            mission_id=mission_id,
            profile_id=profile_id,
            session_id=f"{profile['memory_namespace']}:{request.session_id}",
            request=request.model_dump(mode="json"),
            selected_model=profile["model"],
            created_by=actor_id,
        )
        await self.emit(
            run["id"],
            "run.planned",
            {
                "profile_id": profile_id,
                "model": profile["model"],
                "requested_capabilities": requested_capabilities,
            },
            actor_id,
        )

        for capability_id in requested_capabilities:
            capability = capabilities[capability_id]
            policy_risk = profile["approval_policy"].get(capability_id)
            approval_required = capability["requires_approval"] or policy_risk in {
                "write",
                "privileged",
            }
            if approval_required:
                expires_at = (
                    datetime.now(UTC)
                    + timedelta(minutes=self.settings.approval_ttl_minutes)
                ).isoformat()
                approval = self.store.create_approval(
                    run_id=run["id"],
                    capability_id=capability_id,
                    requested_by=actor_id,
                    requested_payload={},
                    reason=f"Profile {profile['name']} requested {capability['name']}",
                    risk_class=capability["risk_class"],
                    expires_at=expires_at,
                )
                self.store.update_run(run["id"], status="awaiting_approval")
                await self.emit(
                    run["id"],
                    "approval.requested",
                    {
                        "approval_id": approval["id"],
                        "capability_id": capability_id,
                        "expires_at": expires_at,
                    },
                    actor_id,
                )
                return self.store.get_run(run["id"])

        return await self.execute_run(run["id"])

    async def execute_run(self, run_id: str) -> dict[str, Any]:
        """Execute a queued run after its policy and approval prerequisites are satisfied."""

        run = self.store.get_run(run_id)
        profile = self.store.get_profile(run["profile_id"])
        self.store.update_run(run_id, status="running")
        await self.emit(
            run_id,
            "run.started",
            {"profile_id": profile["id"], "model": profile["model"]},
            self.owner_id,
        )

        request = AgentRunRequest.model_validate(run["request"])
        request.session_id = run["session_id"]
        try:
            result = await self.agent_router.execute(
                request, model_override=profile["model"]
            )
        except ModelUnavailableError as exc:
            self.store.update_run(
                run_id, status="failed", error_code="model_unavailable"
            )
            await self.emit(
                run_id,
                "run.failed",
                {"error_code": "model_unavailable", "message": str(exc)},
                self.owner_id,
            )
            raise

        result_payload = result.model_dump(mode="json")
        self.store.update_run(run_id, status="succeeded", result=result_payload)
        await self.emit(
            run_id,
            "run.completed",
            {
                "agent": result.agent.value,
                "model": result.model,
                "latency_ms": result.latency_ms,
                "retrieved_memory_count": result.retrieved_memory_count,
            },
            self.owner_id,
        )
        return self.store.get_run(run_id)

    async def replay_run(self, run_id: str) -> dict[str, Any]:
        """Replay the original request as a new, independently auditable run."""

        source = self.store.get_run(run_id)
        request = AgentRunRequest.model_validate(source["request"])
        request.session_id = f"replay:{source['id']}:{request.session_id}"
        replay = await self.submit_run(
            request=request,
            profile_id=source["profile_id"],
            mission_id=source["mission_id"],
            mission_title=None,
            requested_capabilities=[],
            created_by=self.owner_id,
        )
        await self.emit(
            replay["id"], "run.replayed", {"source_run_id": source["id"]}, self.owner_id
        )
        return replay

    async def run_evaluation_suite(self, suite_id: str) -> list[dict[str, Any]]:
        """Execute bounded evaluation cases and persist simple contract assertions."""

        suites = {suite["id"]: suite for suite in self.store.list_evaluation_suites()}
        suite = suites.get(suite_id)
        if suite is None:
            raise KeyError(f"evaluation suite {suite_id} does not exist")
        profile_id = suite.get("profile_id") or "default-agent"
        profile = self.store.get_profile(profile_id)
        results: list[dict[str, Any]] = []
        for case in self.store.list_evaluation_cases(suite_id):
            try:
                request = AgentRunRequest.model_validate(case["input"])
                request.persist_memory = False
                response = await self.agent_router.execute(
                    request, model_override=profile["model"]
                )
                actual = response.model_dump(mode="json")
                expected = case["expected"]
                failures: list[str] = []
                if (
                    "response_contains" in expected
                    and expected["response_contains"] not in response.response
                ):
                    failures.append("response does not contain expected text")
                if "agent" in expected and expected["agent"] != response.agent.value:
                    failures.append("agent did not match expected route")
                if "model" in expected and expected["model"] != response.model:
                    failures.append("model did not match expected profile")
                assertions = case["assertions"]
                if (
                    "max_latency_ms" in assertions
                    and response.latency_ms > assertions["max_latency_ms"]
                ):
                    failures.append("latency exceeded limit")
                result_status = "passed" if not failures else "failed"
                detail = (
                    "all assertions passed" if not failures else "; ".join(failures)
                )
            except Exception as exc:  # noqa: BLE001 - persisted evaluation failures are expected output
                actual = {}
                result_status = "error"
                detail = f"evaluation execution error: {exc.__class__.__name__}"
            results.append(
                self.store.record_evaluation_result(
                    suite_id, case["id"], result_status, actual, detail
                )
            )
        return results

    async def resolve_approval(
        self,
        approval_id: str,
        decision: str,
        reason: str,
        decided_by: str | None = None,
    ) -> dict[str, Any]:
        """Record a decision and resume a paused run only after approval."""

        actor_id = decided_by or self.owner_id
        approval = self.store.decide_approval(approval_id, decision, actor_id, reason)
        await self.emit(
            approval["run_id"],
            f"approval.{decision}",
            {
                "approval_id": approval_id,
                "capability_id": approval["capability_id"],
                "reason": reason,
            },
            actor_id,
        )
        if decision != "approved":
            self.store.update_run(
                approval["run_id"], status="cancelled", error_code="approval_rejected"
            )
            await self.emit(
                approval["run_id"], "run.cancelled", {"reason": reason}, actor_id
            )
            return self.store.get_run(approval["run_id"])

        self.store.create_receipt(
            run_id=approval["run_id"],
            approval_id=approval_id,
            capability_id=approval["capability_id"],
            status="succeeded",
            input_digest="approval-gated-noop",
            output_digest=None,
            summary="Capability decision approved; model-only execution resumed.",
            actor_id=actor_id,
        )
        return await self.execute_run(approval["run_id"])
