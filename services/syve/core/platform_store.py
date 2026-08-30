"""Durable control-plane store with a tamper-evident run event ledger."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


class PlatformStore:
    """SQLite-backed platform state with append-only, hash-chained run events."""

    def __init__(
        self, database_path: str, max_event_payload_chars: int = 20_000
    ) -> None:
        path = Path(database_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(
            path,
            check_same_thread=False,
            isolation_level=None,
        )
        self._connection.row_factory = sqlite3.Row
        self._max_event_payload_chars = max_event_payload_chars
        self._lock = threading.RLock()
        self._initialize()

    @staticmethod
    def _now() -> str:
        return datetime.now(UTC).isoformat()

    @staticmethod
    def _json(value: dict[str, Any] | list[Any] | None) -> str:
        return json.dumps(value or {}, sort_keys=True, separators=(",", ":"))

    @staticmethod
    def _parse_json(value: str | None) -> dict[str, Any]:
        return json.loads(value) if value else {}

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                yield self._connection
            except Exception:
                self._connection.execute("ROLLBACK")
                raise
            else:
                self._connection.execute("COMMIT")

    def _initialize(self) -> None:
        with self._lock:
            self._connection.executescript(
                """
                PRAGMA foreign_keys = ON;
                PRAGMA journal_mode = WAL;
                PRAGMA busy_timeout = 5000;

                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE,
                    role TEXT NOT NULL CHECK (role IN ('owner', 'operator', 'viewer', 'agent')),
                    api_key_hash TEXT,
                    created_at TEXT NOT NULL,
                    disabled_at TEXT
                );

                CREATE TABLE IF NOT EXISTS agent_profiles (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL UNIQUE,
                    description TEXT NOT NULL,
                    model TEXT NOT NULL,
                    allowed_capabilities_json TEXT NOT NULL,
                    memory_namespace TEXT NOT NULL,
                    execution_profile TEXT NOT NULL,
                    max_iterations INTEGER NOT NULL,
                    max_concurrent_runs INTEGER NOT NULL,
                    approval_policy_json TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS capabilities (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL UNIQUE,
                    description TEXT NOT NULL,
                    risk_class TEXT NOT NULL CHECK (risk_class IN ('read', 'write', 'privileged')),
                    input_schema_json TEXT NOT NULL,
                    output_schema_json TEXT NOT NULL,
                    timeout_seconds INTEGER NOT NULL,
                    idempotent INTEGER NOT NULL DEFAULT 0,
                    requires_approval INTEGER NOT NULL DEFAULT 0,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS missions (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    goal TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('draft', 'active', 'blocked', 'completed', 'cancelled')),
                    created_by TEXT NOT NULL REFERENCES users(id),
                    room_id TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY,
                    mission_id TEXT REFERENCES missions(id),
                    profile_id TEXT NOT NULL REFERENCES agent_profiles(id),
                    session_id TEXT NOT NULL,
                    request_json TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('queued', 'planning', 'running', 'awaiting_approval', 'succeeded', 'failed', 'cancelled')),
                    selected_model TEXT NOT NULL,
                    result_json TEXT,
                    error_code TEXT,
                    started_at TEXT,
                    completed_at TEXT,
                    created_by TEXT NOT NULL REFERENCES users(id),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS run_events (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
                    sequence INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    actor_id TEXT REFERENCES users(id),
                    payload_json TEXT NOT NULL,
                    previous_hash TEXT,
                    event_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(run_id, sequence),
                    UNIQUE(run_id, event_hash)
                );

                CREATE TABLE IF NOT EXISTS approvals (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
                    capability_id TEXT NOT NULL REFERENCES capabilities(id),
                    requested_by TEXT NOT NULL REFERENCES users(id),
                    requested_payload_json TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    risk_class TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected', 'expired', 'cancelled')),
                    expires_at TEXT NOT NULL,
                    decided_by TEXT REFERENCES users(id),
                    decision_reason TEXT,
                    decided_at TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS action_receipts (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
                    approval_id TEXT REFERENCES approvals(id),
                    capability_id TEXT NOT NULL REFERENCES capabilities(id),
                    status TEXT NOT NULL CHECK (status IN ('succeeded', 'failed', 'cancelled')),
                    input_digest TEXT NOT NULL,
                    output_digest TEXT,
                    summary TEXT NOT NULL,
                    actor_id TEXT REFERENCES users(id),
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS skill_proposals (
                    id TEXT PRIMARY KEY,
                    profile_id TEXT NOT NULL REFERENCES agent_profiles(id),
                    source_run_id TEXT REFERENCES runs(id),
                    name TEXT NOT NULL,
                    description TEXT NOT NULL,
                    content TEXT NOT NULL,
                    declared_capabilities_json TEXT NOT NULL,
                    test_spec_json TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('draft', 'pending_review', 'approved', 'rejected', 'retired')),
                    version INTEGER NOT NULL,
                    reviewed_by TEXT REFERENCES users(id),
                    review_reason TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS evaluation_suites (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL UNIQUE,
                    description TEXT NOT NULL,
                    profile_id TEXT REFERENCES agent_profiles(id),
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS evaluation_cases (
                    id TEXT PRIMARY KEY,
                    suite_id TEXT NOT NULL REFERENCES evaluation_suites(id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    input_json TEXT NOT NULL,
                    expected_json TEXT NOT NULL,
                    assertions_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS evaluation_results (
                    id TEXT PRIMARY KEY,
                    suite_id TEXT NOT NULL REFERENCES evaluation_suites(id) ON DELETE CASCADE,
                    case_id TEXT NOT NULL REFERENCES evaluation_cases(id) ON DELETE CASCADE,
                    status TEXT NOT NULL CHECK (status IN ('passed', 'failed', 'error')),
                    actual_json TEXT NOT NULL,
                    detail TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS channel_adapters (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL UNIQUE,
                    adapter_type TEXT NOT NULL,
                    config_json TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS external_identities (
                    id TEXT PRIMARY KEY,
                    adapter_id TEXT NOT NULL REFERENCES channel_adapters(id),
                    external_subject TEXT NOT NULL,
                    user_id TEXT REFERENCES users(id),
                    allowed_profile_id TEXT REFERENCES agent_profiles(id),
                    session_scope TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('pending', 'active', 'revoked')),
                    created_at TEXT NOT NULL,
                    UNIQUE(adapter_id, external_subject)
                );

                CREATE TABLE IF NOT EXISTS rooms (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL,
                    mission_id TEXT REFERENCES missions(id),
                    created_by TEXT NOT NULL REFERENCES users(id),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS room_members (
                    room_id TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    role TEXT NOT NULL CHECK (role IN ('owner', 'editor', 'viewer', 'agent')),
                    joined_at TEXT NOT NULL,
                    PRIMARY KEY(room_id, user_id)
                );

                CREATE TABLE IF NOT EXISTS artifacts (
                    id TEXT PRIMARY KEY,
                    run_id TEXT REFERENCES runs(id),
                    room_id TEXT REFERENCES rooms(id),
                    artifact_type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content_json TEXT NOT NULL,
                    source_url TEXT,
                    created_by TEXT REFERENCES users(id),
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS capability_packs (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    version TEXT NOT NULL,
                    manifest_json TEXT NOT NULL,
                    content_digest TEXT NOT NULL,
                    source TEXT NOT NULL,
                    verification_status TEXT NOT NULL CHECK (verification_status IN ('unverified', 'verified', 'failed')),
                    activation_status TEXT NOT NULL CHECK (activation_status IN ('staged', 'active', 'disabled', 'rolled_back')),
                    installed_by TEXT REFERENCES users(id),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(name, version)
                );

                CREATE INDEX IF NOT EXISTS idx_runs_mission ON runs(mission_id, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_run_events_run ON run_events(run_id, sequence);
                CREATE INDEX IF NOT EXISTS idx_approvals_status ON approvals(status, expires_at);
                CREATE INDEX IF NOT EXISTS idx_artifacts_room ON artifacts(room_id, created_at DESC);
                """
            )

    def ensure_user(self, username: str, role: str = "owner") -> dict[str, Any]:
        """Create or return a durable principal for legacy API-key callers."""

        with self._transaction() as connection:
            row = connection.execute(
                "SELECT * FROM users WHERE username = ?", (username,)
            ).fetchone()
            if row:
                return dict(row)
            user_id = str(uuid.uuid4())
            now = self._now()
            connection.execute(
                "INSERT INTO users (id, username, role, created_at) VALUES (?, ?, ?, ?)",
                (user_id, username, role, now),
            )
            return dict(
                connection.execute(
                    "SELECT * FROM users WHERE id = ?", (user_id,)
                ).fetchone()
            )

    def seed_defaults(self, owner_id: str, models: dict[str, str]) -> None:
        """Install safe built-in capabilities and profiles idempotently."""

        now = self._now()
        capabilities = (
            (
                "model.generate",
                "Generate a bounded response through the configured local model.",
                "read",
                90,
                False,
                False,
            ),
            (
                "memory.search",
                "Search session-scoped semantic memory.",
                "read",
                30,
                True,
                False,
            ),
            (
                "skill.propose",
                "Draft a reusable procedure for human review.",
                "write",
                30,
                False,
                True,
            ),
            (
                "artifact.publish",
                "Publish a mission artifact to an authorized room.",
                "write",
                30,
                False,
                True,
            ),
        )
        profiles = (
            (
                "default-agent",
                "General Assistant",
                "A bounded general-purpose local agent with no external mutation tools.",
                models["messaging"],
                ["model.generate", "memory.search"],
                "default",
                "read_only",
                4,
                1,
                {},
            ),
            (
                "research-reader",
                "Research Reader",
                "A read-only profile for analyzing supplied or retrieved information.",
                models["research"],
                ["model.generate", "memory.search"],
                "research",
                "read_only",
                6,
                2,
                {},
            ),
            (
                "task-planner",
                "Task Planner",
                "A bounded planning profile that produces phased, reviewable work plans.",
                models["task"],
                ["model.generate", "memory.search", "skill.propose"],
                "planning",
                "read_only",
                6,
                1,
                {"skill.propose": "write"},
            ),
        )
        with self._transaction() as connection:
            for (
                capability_id,
                description,
                risk_class,
                timeout,
                idempotent,
                approval,
            ) in capabilities:
                connection.execute(
                    """INSERT INTO capabilities
                       (id, name, description, risk_class, input_schema_json, output_schema_json,
                        timeout_seconds, idempotent, requires_approval, enabled, created_at, updated_at)
                       VALUES (?, ?, ?, ?, '{}', '{}', ?, ?, ?, 1, ?, ?)
                       ON CONFLICT(id) DO NOTHING""",
                    (
                        capability_id,
                        capability_id,
                        description,
                        risk_class,
                        timeout,
                        idempotent,
                        approval,
                        now,
                        now,
                    ),
                )
            for profile in profiles:
                (
                    profile_id,
                    name,
                    description,
                    model,
                    allowed,
                    namespace,
                    execution,
                    iterations,
                    concurrency,
                    policy,
                ) = profile
                connection.execute(
                    """INSERT INTO agent_profiles
                       (id, name, description, model, allowed_capabilities_json, memory_namespace,
                        execution_profile, max_iterations, max_concurrent_runs, approval_policy_json,
                        enabled, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                       ON CONFLICT(id) DO NOTHING""",
                    (
                        profile_id,
                        name,
                        description,
                        model,
                        self._json(allowed),
                        namespace,
                        execution,
                        iterations,
                        concurrency,
                        self._json(policy),
                        now,
                        now,
                    ),
                )

    def _profile_item(self, row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["allowed_capabilities"] = json.loads(item.pop("allowed_capabilities_json"))
        item["approval_policy"] = self._parse_json(item.pop("approval_policy_json"))
        item["enabled"] = bool(item["enabled"])
        return item

    def _capability_item(self, row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["input_schema"] = self._parse_json(item.pop("input_schema_json"))
        item["output_schema"] = self._parse_json(item.pop("output_schema_json"))
        item["idempotent"] = bool(item["idempotent"])
        item["requires_approval"] = bool(item["requires_approval"])
        item["enabled"] = bool(item["enabled"])
        return item

    def upsert_capability(self, payload: dict[str, Any]) -> dict[str, Any]:
        now = self._now()
        with self._transaction() as connection:
            connection.execute(
                """INSERT INTO capabilities
                   (id, name, description, risk_class, input_schema_json, output_schema_json,
                    timeout_seconds, idempotent, requires_approval, enabled, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET name=excluded.name, description=excluded.description,
                   risk_class=excluded.risk_class, input_schema_json=excluded.input_schema_json,
                   output_schema_json=excluded.output_schema_json, timeout_seconds=excluded.timeout_seconds,
                   idempotent=excluded.idempotent, requires_approval=excluded.requires_approval, updated_at=excluded.updated_at""",
                (
                    payload["id"],
                    payload["name"],
                    payload["description"],
                    payload["risk_class"],
                    self._json(payload.get("input_schema")),
                    self._json(payload.get("output_schema")),
                    payload["timeout_seconds"],
                    payload.get("idempotent", False),
                    payload.get("requires_approval", False),
                    now,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM capabilities WHERE id = ?", (payload["id"],)
            ).fetchone()
            assert row is not None
            return self._capability_item(row)

    def list_capabilities(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM capabilities ORDER BY risk_class, id"
            ).fetchall()
            return [self._capability_item(row) for row in rows]

    def get_capabilities(self, capability_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not capability_ids:
            return {}
        with self._lock:
            placeholders = ",".join("?" * len(capability_ids))
            rows = self._connection.execute(
                f"SELECT * FROM capabilities WHERE id IN ({placeholders})",
                capability_ids,
            ).fetchall()
            capabilities = {row["id"]: self._capability_item(row) for row in rows}
            missing = set(capability_ids) - set(capabilities.keys())
            if missing:
                # To match the behavior of get_capability which raises KeyError for the first missing one
                # we can just raise it for any missing one
                raise KeyError(f"capability {next(iter(missing))} does not exist")
            return capabilities

    def get_capability(self, capability_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM capabilities WHERE id = ?", (capability_id,)
            ).fetchone()
            if not row:
                raise KeyError(f"capability {capability_id} does not exist")
            return self._capability_item(row)

    def upsert_profile(self, payload: dict[str, Any]) -> dict[str, Any]:
        now = self._now()
        with self._transaction() as connection:
            connection.execute(
                """INSERT INTO agent_profiles
                   (id, name, description, model, allowed_capabilities_json, memory_namespace,
                    execution_profile, max_iterations, max_concurrent_runs, approval_policy_json,
                    enabled, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET name=excluded.name, description=excluded.description,
                   model=excluded.model, allowed_capabilities_json=excluded.allowed_capabilities_json,
                   memory_namespace=excluded.memory_namespace, execution_profile=excluded.execution_profile,
                   max_iterations=excluded.max_iterations, max_concurrent_runs=excluded.max_concurrent_runs,
                   approval_policy_json=excluded.approval_policy_json, updated_at=excluded.updated_at""",
                (
                    payload["id"],
                    payload["name"],
                    payload["description"],
                    payload["model"],
                    self._json(payload.get("allowed_capabilities")),
                    payload["memory_namespace"],
                    payload["execution_profile"],
                    payload["max_iterations"],
                    payload["max_concurrent_runs"],
                    self._json(payload.get("approval_policy")),
                    now,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM agent_profiles WHERE id = ?", (payload["id"],)
            ).fetchone()
            assert row is not None
            return self._profile_item(row)

    def list_profiles(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM agent_profiles ORDER BY name"
            ).fetchall()
            return [self._profile_item(row) for row in rows]

    def get_profile(self, profile_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM agent_profiles WHERE id = ?", (profile_id,)
            ).fetchone()
            if not row:
                raise KeyError(f"agent profile {profile_id} does not exist")
            return self._profile_item(row)

    def create_mission(self, title: str, goal: str, created_by: str) -> dict[str, Any]:
        mission_id = str(uuid.uuid4())
        now = self._now()
        with self._transaction() as connection:
            connection.execute(
                """INSERT INTO missions (id, title, goal, status, created_by, created_at, updated_at)
                   VALUES (?, ?, ?, 'active', ?, ?, ?)""",
                (mission_id, title, goal, created_by, now, now),
            )
            return dict(
                connection.execute(
                    "SELECT * FROM missions WHERE id = ?", (mission_id,)
                ).fetchone()
            )

    def list_missions(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM missions ORDER BY updated_at DESC LIMIT 100"
            ).fetchall()
            return [dict(row) for row in rows]

    def create_run(
        self,
        *,
        mission_id: str | None,
        profile_id: str,
        session_id: str,
        request: dict[str, Any],
        selected_model: str,
        created_by: str,
    ) -> dict[str, Any]:
        run_id = str(uuid.uuid4())
        now = self._now()
        with self._transaction() as connection:
            connection.execute(
                """INSERT INTO runs
                   (id, mission_id, profile_id, session_id, request_json, status, selected_model, created_by, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, 'queued', ?, ?, ?, ?)""",
                (
                    run_id,
                    mission_id,
                    profile_id,
                    session_id,
                    self._json(request),
                    selected_model,
                    created_by,
                    now,
                    now,
                ),
            )
        self.append_event(
            run_id,
            "run.queued",
            {"profile_id": profile_id, "mission_id": mission_id},
            created_by,
        )
        return self.get_run(run_id)

    def update_run(
        self,
        run_id: str,
        *,
        status: str,
        result: dict[str, Any] | None = None,
        error_code: str | None = None,
    ) -> dict[str, Any]:
        now = self._now()
        terminal = status in {"succeeded", "failed", "cancelled"}
        with self._transaction() as connection:
            cursor = connection.execute(
                """UPDATE runs
                   SET status = ?, result_json = COALESCE(?, result_json), error_code = ?,
                       started_at = CASE WHEN started_at IS NULL AND ? = 'running' THEN ? ELSE started_at END,
                       completed_at = CASE WHEN ? THEN ? ELSE completed_at END,
                       updated_at = ?
                   WHERE id = ?""",
                (
                    status,
                    self._json(result) if result is not None else None,
                    error_code,
                    status,
                    now,
                    terminal,
                    now,
                    now,
                    run_id,
                ),
            )
            if cursor.rowcount == 0:
                raise KeyError(f"run {run_id} does not exist")
        return self.get_run(run_id)

    def append_event(
        self,
        run_id: str,
        event_type: str,
        payload: dict[str, Any] | None,
        actor_id: str | None,
    ) -> dict[str, Any]:
        """Append an immutable event whose digest includes the previous event digest."""

        event_id = str(uuid.uuid4())
        now = self._now()
        payload_json = self._json(payload)
        if len(payload_json) > self._max_event_payload_chars:
            raise ValueError(
                f"event payload exceeds configured maximum of {self._max_event_payload_chars} characters"
            )
        with self._transaction() as connection:
            latest = connection.execute(
                "SELECT sequence, event_hash FROM run_events WHERE run_id = ? ORDER BY sequence DESC LIMIT 1",
                (run_id,),
            ).fetchone()
            sequence = int(latest["sequence"]) + 1 if latest else 1
            previous_hash = str(latest["event_hash"]) if latest else None
            digest_input = self._json(
                {
                    "run_id": run_id,
                    "sequence": sequence,
                    "event_type": event_type,
                    "actor_id": actor_id,
                    "payload": json.loads(payload_json),
                    "previous_hash": previous_hash,
                    "created_at": now,
                }
            )
            event_hash = hashlib.sha256(digest_input.encode()).hexdigest()
            connection.execute(
                """INSERT INTO run_events
                   (id, run_id, sequence, event_type, actor_id, payload_json, previous_hash, event_hash, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    event_id,
                    run_id,
                    sequence,
                    event_type,
                    actor_id,
                    payload_json,
                    previous_hash,
                    event_hash,
                    now,
                ),
            )
            connection.execute(
                "UPDATE runs SET updated_at = ? WHERE id = ?", (now, run_id)
            )
        return self.get_event(event_id)

    def get_event(self, event_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM run_events WHERE id = ?", (event_id,)
            ).fetchone()
            if not row:
                raise KeyError(f"event {event_id} does not exist")
            item = dict(row)
            item["payload"] = self._parse_json(item.pop("payload_json"))
            return item

    def get_run(self, run_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM runs WHERE id = ?", (run_id,)
            ).fetchone()
            if not row:
                raise KeyError(f"run {run_id} does not exist")
            item = dict(row)
            item["request"] = self._parse_json(item.pop("request_json"))
            item["result"] = (
                self._parse_json(item.pop("result_json"))
                if item.get("result_json")
                else None
            )
            return item

    def list_run_events(
        self, run_id: str, after_sequence: int = 0
    ) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM run_events WHERE run_id = ? AND sequence > ? ORDER BY sequence ASC",
                (run_id, after_sequence),
            ).fetchall()
            items = []
            for row in rows:
                item = dict(row)
                item["payload"] = self._parse_json(item.pop("payload_json"))
                items.append(item)
            return items

    def verify_run_ledger(self, run_id: str) -> bool:
        """Verify sequence and hash-link integrity for a run without exposing payloads."""

        events = self.list_run_events(run_id)
        previous_hash: str | None = None
        for expected_sequence, event in enumerate(events, start=1):
            if (
                event["sequence"] != expected_sequence
                or event["previous_hash"] != previous_hash
            ):
                return False
            digest_input = self._json(
                {
                    "run_id": run_id,
                    "sequence": event["sequence"],
                    "event_type": event["event_type"],
                    "actor_id": event["actor_id"],
                    "payload": event["payload"],
                    "previous_hash": event["previous_hash"],
                    "created_at": event["created_at"],
                }
            )
            if hashlib.sha256(digest_input.encode()).hexdigest() != event["event_hash"]:
                return False
            previous_hash = event["event_hash"]
        return True

    def _skill_item(self, row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["declared_capabilities"] = json.loads(
            item.pop("declared_capabilities_json")
        )
        item["test_spec"] = self._parse_json(item.pop("test_spec_json"))
        return item

    def create_skill_proposal(self, payload: dict[str, Any]) -> dict[str, Any]:
        proposal_id = str(uuid.uuid4())
        now = self._now()
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT COALESCE(MAX(version), 0) + 1 AS next_version FROM skill_proposals WHERE name = ?",
                (payload["name"],),
            ).fetchone()
            assert row is not None
            connection.execute(
                """INSERT INTO skill_proposals
                   (id, profile_id, source_run_id, name, description, content, declared_capabilities_json,
                    test_spec_json, status, version, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending_review', ?, ?, ?)""",
                (
                    proposal_id,
                    payload["profile_id"],
                    payload.get("source_run_id"),
                    payload["name"],
                    payload["description"],
                    payload["content"],
                    self._json(payload.get("declared_capabilities")),
                    self._json(payload.get("test_spec")),
                    row["next_version"],
                    now,
                    now,
                ),
            )
            item = connection.execute(
                "SELECT * FROM skill_proposals WHERE id = ?", (proposal_id,)
            ).fetchone()
            assert item is not None
            return self._skill_item(item)

    def list_skill_proposals(
        self, status_filter: str | None = None
    ) -> list[dict[str, Any]]:
        with self._lock:
            if status_filter:
                rows = self._connection.execute(
                    "SELECT * FROM skill_proposals WHERE status = ? ORDER BY updated_at DESC",
                    (status_filter,),
                ).fetchall()
            else:
                rows = self._connection.execute(
                    "SELECT * FROM skill_proposals ORDER BY updated_at DESC"
                ).fetchall()
            return [self._skill_item(row) for row in rows]

    def decide_skill_proposal(
        self, proposal_id: str, decision: str, reviewed_by: str, reason: str
    ) -> dict[str, Any]:
        now = self._now()
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT * FROM skill_proposals WHERE id = ?", (proposal_id,)
            ).fetchone()
            if not row:
                raise KeyError(f"skill proposal {proposal_id} does not exist")
            if row["status"] not in {"draft", "pending_review"}:
                raise ValueError(
                    f"skill proposal {proposal_id} is already {row['status']}"
                )
            connection.execute(
                """UPDATE skill_proposals
                   SET status = ?, reviewed_by = ?, review_reason = ?, updated_at = ?
                   WHERE id = ?""",
                (decision, reviewed_by, reason, now, proposal_id),
            )
            updated = connection.execute(
                "SELECT * FROM skill_proposals WHERE id = ?", (proposal_id,)
            ).fetchone()
            assert updated is not None
            return self._skill_item(updated)

    def create_evaluation_suite(self, payload: dict[str, Any]) -> dict[str, Any]:
        suite_id = str(uuid.uuid4())
        now = self._now()
        with self._transaction() as connection:
            connection.execute(
                """INSERT INTO evaluation_suites (id, name, description, profile_id, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    suite_id,
                    payload["name"],
                    payload["description"],
                    payload.get("profile_id"),
                    now,
                ),
            )
            return dict(
                connection.execute(
                    "SELECT * FROM evaluation_suites WHERE id = ?", (suite_id,)
                ).fetchone()
            )

    def list_evaluation_suites(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM evaluation_suites ORDER BY name"
            ).fetchall()
            items = []
            for row in rows:
                item = dict(row)
                item["enabled"] = bool(item["enabled"])
                items.append(item)
            return items

    def create_evaluation_case(
        self, suite_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        case_id = str(uuid.uuid4())
        now = self._now()
        with self._transaction() as connection:
            suite = connection.execute(
                "SELECT id FROM evaluation_suites WHERE id = ?", (suite_id,)
            ).fetchone()
            if not suite:
                raise KeyError(f"evaluation suite {suite_id} does not exist")
            connection.execute(
                """INSERT INTO evaluation_cases
                   (id, suite_id, name, input_json, expected_json, assertions_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    case_id,
                    suite_id,
                    payload["name"],
                    self._json(payload["input"]),
                    self._json(payload["expected"]),
                    self._json(payload.get("assertions")),
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM evaluation_cases WHERE id = ?", (case_id,)
            ).fetchone()
            assert row is not None
            return self._evaluation_case_item(row)

    def _evaluation_case_item(self, row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["input"] = self._parse_json(item.pop("input_json"))
        item["expected"] = self._parse_json(item.pop("expected_json"))
        item["assertions"] = self._parse_json(item.pop("assertions_json"))
        return item

    def list_evaluation_cases(self, suite_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM evaluation_cases WHERE suite_id = ? ORDER BY created_at",
                (suite_id,),
            ).fetchall()
            return [self._evaluation_case_item(row) for row in rows]

    def record_evaluation_result(
        self,
        suite_id: str,
        case_id: str,
        status: str,
        actual: dict[str, Any],
        detail: str,
    ) -> dict[str, Any]:
        result_id = str(uuid.uuid4())
        now = self._now()
        with self._transaction() as connection:
            connection.execute(
                """INSERT INTO evaluation_results (id, suite_id, case_id, status, actual_json, detail, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (result_id, suite_id, case_id, status, self._json(actual), detail, now),
            )
            item = dict(
                connection.execute(
                    "SELECT * FROM evaluation_results WHERE id = ?", (result_id,)
                ).fetchone()
            )
            item["actual"] = self._parse_json(item.pop("actual_json"))
            return item

    def _adapter_item(self, row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["config"] = self._parse_json(item.pop("config_json"))
        item["enabled"] = bool(item["enabled"])
        return item

    def create_channel_adapter(self, payload: dict[str, Any]) -> dict[str, Any]:
        adapter_id = str(uuid.uuid4())
        now = self._now()
        with self._transaction() as connection:
            connection.execute(
                """INSERT INTO channel_adapters (id, name, adapter_type, config_json, enabled, created_at, updated_at)
                   VALUES (?, ?, ?, ?, 0, ?, ?)""",
                (
                    adapter_id,
                    payload["name"],
                    payload["adapter_type"],
                    self._json(payload.get("config")),
                    now,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM channel_adapters WHERE id = ?", (adapter_id,)
            ).fetchone()
            assert row is not None
            return self._adapter_item(row)

    def list_channel_adapters(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM channel_adapters ORDER BY name"
            ).fetchall()
            return [self._adapter_item(row) for row in rows]

    def get_channel_adapter(self, adapter_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM channel_adapters WHERE id = ?", (adapter_id,)
            ).fetchone()
            if not row:
                raise KeyError(f"channel adapter {adapter_id} does not exist")
            return self._adapter_item(row)

    def set_channel_adapter_enabled(
        self, adapter_id: str, enabled: bool
    ) -> dict[str, Any]:
        now = self._now()
        with self._transaction() as connection:
            cursor = connection.execute(
                "UPDATE channel_adapters SET enabled = ?, updated_at = ? WHERE id = ?",
                (enabled, now, adapter_id),
            )
            if cursor.rowcount == 0:
                raise KeyError(f"channel adapter {adapter_id} does not exist")
            row = connection.execute(
                "SELECT * FROM channel_adapters WHERE id = ?", (adapter_id,)
            ).fetchone()
            assert row is not None
            return self._adapter_item(row)

    def _identity_item(self, row: sqlite3.Row) -> dict[str, Any]:
        return dict(row)

    def create_external_identity(self, payload: dict[str, Any]) -> dict[str, Any]:
        identity_id = str(uuid.uuid4())
        now = self._now()
        with self._transaction() as connection:
            adapter = connection.execute(
                "SELECT id FROM channel_adapters WHERE id = ?", (payload["adapter_id"],)
            ).fetchone()
            if not adapter:
                raise KeyError(
                    f"channel adapter {payload['adapter_id']} does not exist"
                )
            connection.execute(
                """INSERT INTO external_identities
                   (id, adapter_id, external_subject, user_id, allowed_profile_id, session_scope, status, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)""",
                (
                    identity_id,
                    payload["adapter_id"],
                    payload["external_subject"],
                    payload.get("user_id"),
                    payload.get("allowed_profile_id"),
                    payload["session_scope"],
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM external_identities WHERE id = ?", (identity_id,)
            ).fetchone()
            assert row is not None
            return self._identity_item(row)

    def set_external_identity_status(
        self, identity_id: str, status: str
    ) -> dict[str, Any]:
        with self._transaction() as connection:
            cursor = connection.execute(
                "UPDATE external_identities SET status = ? WHERE id = ?",
                (status, identity_id),
            )
            if cursor.rowcount == 0:
                raise KeyError(f"external identity {identity_id} does not exist")
            row = connection.execute(
                "SELECT * FROM external_identities WHERE id = ?", (identity_id,)
            ).fetchone()
            assert row is not None
            return self._identity_item(row)

    def resolve_external_identity(
        self, adapter_id: str, external_subject: str
    ) -> dict[str, Any] | None:
        with self._lock:
            row = self._connection.execute(
                """SELECT i.* FROM external_identities AS i
                   JOIN channel_adapters AS a ON a.id = i.adapter_id
                   WHERE i.adapter_id = ? AND i.external_subject = ? AND i.status = 'active' AND a.enabled = 1""",
                (adapter_id, external_subject),
            ).fetchone()
            return self._identity_item(row) if row else None

    def create_room(self, payload: dict[str, Any], created_by: str) -> dict[str, Any]:
        room_id = str(uuid.uuid4())
        now = self._now()
        with self._transaction() as connection:
            connection.execute(
                """INSERT INTO rooms (id, name, description, mission_id, created_by, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    room_id,
                    payload["name"],
                    payload["description"],
                    payload.get("mission_id"),
                    created_by,
                    now,
                    now,
                ),
            )
            connection.execute(
                "INSERT INTO room_members (room_id, user_id, role, joined_at) VALUES (?, ?, 'owner', ?)",
                (room_id, created_by, now),
            )
            row = connection.execute(
                "SELECT * FROM rooms WHERE id = ?", (room_id,)
            ).fetchone()
            assert row is not None
            return dict(row)

    def list_rooms(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM rooms ORDER BY updated_at DESC"
            ).fetchall()
            return [dict(row) for row in rows]

    def create_artifact(
        self, room_id: str, payload: dict[str, Any], created_by: str
    ) -> dict[str, Any]:
        artifact_id = str(uuid.uuid4())
        now = self._now()
        with self._transaction() as connection:
            room = connection.execute(
                "SELECT id FROM rooms WHERE id = ?", (room_id,)
            ).fetchone()
            if not room:
                raise KeyError(f"room {room_id} does not exist")
            connection.execute(
                """INSERT INTO artifacts
                   (id, run_id, room_id, artifact_type, title, content_json, source_url, created_by, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    artifact_id,
                    payload.get("run_id"),
                    room_id,
                    payload["artifact_type"],
                    payload["title"],
                    self._json(payload.get("content")),
                    payload.get("source_url"),
                    created_by,
                    now,
                ),
            )
            connection.execute(
                "UPDATE rooms SET updated_at = ? WHERE id = ?", (now, room_id)
            )
            item = dict(
                connection.execute(
                    "SELECT * FROM artifacts WHERE id = ?", (artifact_id,)
                ).fetchone()
            )
            item["content"] = self._parse_json(item.pop("content_json"))
            return item

    def list_room_artifacts(self, room_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM artifacts WHERE room_id = ? ORDER BY created_at DESC",
                (room_id,),
            ).fetchall()
            items = []
            for row in rows:
                item = dict(row)
                item["content"] = self._parse_json(item.pop("content_json"))
                items.append(item)
            return items

    def _pack_item(self, row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["manifest"] = self._parse_json(item.pop("manifest_json"))
        return item

    def stage_capability_pack(
        self, payload: dict[str, Any], installed_by: str
    ) -> dict[str, Any]:
        pack_id = str(uuid.uuid4())
        now = self._now()
        manifest = payload["manifest"]
        signed_manifest = {
            key: value for key, value in manifest.items() if key != "integrity"
        }
        content_digest = hashlib.sha256(
            self._json(signed_manifest).encode()
        ).hexdigest()
        verification = (
            "verified"
            if manifest.get("integrity", {}).get("sha256") == content_digest
            else "unverified"
        )
        with self._transaction() as connection:
            connection.execute(
                """INSERT INTO capability_packs
                   (id, name, version, manifest_json, content_digest, source, verification_status,
                    activation_status, installed_by, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'staged', ?, ?, ?)""",
                (
                    pack_id,
                    payload["name"],
                    payload["version"],
                    self._json(manifest),
                    content_digest,
                    payload["source"],
                    verification,
                    installed_by,
                    now,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM capability_packs WHERE id = ?", (pack_id,)
            ).fetchone()
            assert row is not None
            return self._pack_item(row)

    def list_capability_packs(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM capability_packs ORDER BY updated_at DESC"
            ).fetchall()
            return [self._pack_item(row) for row in rows]

    def decide_capability_pack(self, pack_id: str, decision: str) -> dict[str, Any]:
        status_map = {
            "activate": "active",
            "disable": "disabled",
            "rollback": "rolled_back",
        }
        next_status = status_map[decision]
        now = self._now()
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT * FROM capability_packs WHERE id = ?", (pack_id,)
            ).fetchone()
            if not row:
                raise KeyError(f"capability pack {pack_id} does not exist")
            if decision == "activate" and row["verification_status"] != "verified":
                raise PermissionError("only verified capability packs can be activated")
            connection.execute(
                "UPDATE capability_packs SET activation_status = ?, updated_at = ? WHERE id = ?",
                (next_status, now, pack_id),
            )
            updated = connection.execute(
                "SELECT * FROM capability_packs WHERE id = ?", (pack_id,)
            ).fetchone()
            assert updated is not None
            return self._pack_item(updated)

    def _approval_item(self, row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["requested_payload"] = self._parse_json(item.pop("requested_payload_json"))
        return item

    def create_approval(
        self,
        *,
        run_id: str,
        capability_id: str,
        requested_by: str,
        requested_payload: dict[str, Any],
        reason: str,
        risk_class: str,
        expires_at: str,
    ) -> dict[str, Any]:
        approval_id = str(uuid.uuid4())
        now = self._now()
        with self._transaction() as connection:
            connection.execute(
                """INSERT INTO approvals
                   (id, run_id, capability_id, requested_by, requested_payload_json, reason,
                    risk_class, status, expires_at, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)""",
                (
                    approval_id,
                    run_id,
                    capability_id,
                    requested_by,
                    self._json(requested_payload),
                    reason,
                    risk_class,
                    expires_at,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM approvals WHERE id = ?", (approval_id,)
            ).fetchone()
            assert row is not None
            return self._approval_item(row)

    def list_approvals(self, status_filter: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            self._connection.execute(
                "UPDATE approvals SET status = 'expired' WHERE status = 'pending' AND expires_at < ?",
                (self._now(),),
            )
            if status_filter:
                rows = self._connection.execute(
                    "SELECT * FROM approvals WHERE status = ? ORDER BY created_at DESC",
                    (status_filter,),
                ).fetchall()
            else:
                rows = self._connection.execute(
                    "SELECT * FROM approvals ORDER BY created_at DESC"
                ).fetchall()
            return [self._approval_item(row) for row in rows]

    def decide_approval(
        self, approval_id: str, decision: str, decided_by: str, reason: str
    ) -> dict[str, Any]:
        now = self._now()
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT * FROM approvals WHERE id = ?", (approval_id,)
            ).fetchone()
            if not row:
                raise KeyError(f"approval {approval_id} does not exist")
            if row["status"] != "pending":
                raise ValueError(f"approval {approval_id} is already {row['status']}")
            if row["expires_at"] < now:
                connection.execute(
                    "UPDATE approvals SET status = 'expired' WHERE id = ?",
                    (approval_id,),
                )
                raise ValueError(f"approval {approval_id} has expired")
            connection.execute(
                """UPDATE approvals SET status = ?, decided_by = ?, decision_reason = ?, decided_at = ?
                   WHERE id = ?""",
                (decision, decided_by, reason, now, approval_id),
            )
            updated = connection.execute(
                "SELECT * FROM approvals WHERE id = ?", (approval_id,)
            ).fetchone()
            assert updated is not None
            return self._approval_item(updated)

    def create_receipt(
        self,
        *,
        run_id: str,
        approval_id: str | None,
        capability_id: str,
        status: str,
        input_digest: str,
        output_digest: str | None,
        summary: str,
        actor_id: str | None,
    ) -> dict[str, Any]:
        receipt_id = str(uuid.uuid4())
        now = self._now()
        with self._transaction() as connection:
            connection.execute(
                """INSERT INTO action_receipts
                   (id, run_id, approval_id, capability_id, status, input_digest, output_digest,
                    summary, actor_id, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    receipt_id,
                    run_id,
                    approval_id,
                    capability_id,
                    status,
                    input_digest,
                    output_digest,
                    summary,
                    actor_id,
                    now,
                ),
            )
            return dict(
                connection.execute(
                    "SELECT * FROM action_receipts WHERE id = ?", (receipt_id,)
                ).fetchone()
            )

    def close(self) -> None:
        with self._lock:
            self._connection.close()
