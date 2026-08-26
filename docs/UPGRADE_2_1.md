# T-Rex Claw 2.1 Migration Guide

**Release:** 2.1.0  
**Scope:** Mission Control and governed agent-platform capabilities

## Purpose

T-Rex Claw 2.1 extends the 2.0 bounded agent runtime into a **single-operator Mission Control platform**. It adds a durable SQLite control-plane database inside the existing `syve_data` volume, an append-only hash-chained event ledger for platform runs, policy-scoped agent profiles, reviewable approvals and skills, collaboration rooms, evaluation/replay endpoints, staged capability packs, and HMAC-protected inbound channel-adapter foundations.

> **Trust-boundary statement:** This release is intentionally a **single trusted operator cell**. The existing `API_KEY` authenticates the control plane as a whole; it does not provide hostile multi-tenant identity separation. Separate deployments, credentials, and host trust domains are required for mutually untrusted operators or organizations.

## Deployment changes

No external database migration command is required. On startup, Syve applies additive `CREATE TABLE IF NOT EXISTS` statements to `${PLATFORM_DATABASE_PATH:-/data/trexclaw-platform.db}`. The default path is within the pre-existing durable `syve_data` volume. Existing v2.0 agents, memory data, health checks, and API paths remain compatible.

| Configuration | Default | Purpose |
| --- | --- | --- |
| `PLATFORM_ENABLED` | `true` | Enables platform-store startup and Mission Control routes. |
| `PLATFORM_DATABASE_PATH` | `/data/trexclaw-platform.db` | Durable SQLite path for missions, profiles, ledger events, approvals, rooms, and governance records. |
| `EVENT_STREAM_POLL_SECONDS` | `0.5` | Declared event-stream tuning value for clients that choose polling; durable replay remains canonical. |
| `APPROVAL_TTL_MINUTES` | `30` | Maximum duration for a pending capability approval before it expires. |
| `MAX_EVENT_PAYLOAD_CHARS` | `20000` | Declared event-payload bound for future capability adapters; do not place secrets or unbounded raw documents in event payloads. |

The `openclaw-control` nginx service now serves the Mission Control interface and proxies same-origin `/api/` requests internally to Syve. Operators should use `https://control.${DOMAIN}`. This removes a browser CORS dependency and keeps the local API key within a same-origin UI flow.

## Operator workflow

A new mission chooses a profile, starts a durable run, and records `run.queued`, `run.planned`, `run.started`, and terminal events in a hash chain. The control UI retrieves this canonical history and can call the integrity endpoint. Event payloads are deliberately operational metadata, not a substitute for storing model secrets or complete untrusted source documents.

| Object | Operational rule |
| --- | --- |
| **Profile** | Declares model, memory namespace, execution mode, iteration bound, capability allowlist, and approval policy. The built-in profiles are read-only. |
| **Capability** | Has declared risk, schemas, timeout, idempotency, enablement, and approval requirement. It must be in the profile allowlist before a run can request it. |
| **Approval** | A run pauses at `awaiting_approval` for a declared consequential capability. A rejection cancels the run; an approval is recorded with a receipt before bounded model execution resumes. |
| **Skill** | A proposal is `pending_review` first. Model output does not silently modify active skills or capabilities. |
| **Evaluation** | A suite stores representative inputs, expected contract values, and optional latency assertions. Running it stores `passed`, `failed`, or `error` records. |
| **Room and artifact** | Rooms group durable human-and-agent evidence. Artifacts may link to a run, source URL, plan, patch, or evaluation result. |
| **Channel adapter** | Starts disabled. An inbound request must carry a valid HMAC signature from the adapter secret environment reference and a paired external identity bound to a profile. |
| **Capability pack** | Is staged by default. Activation requires a manifest publisher, a capability list, and a SHA-256 integrity value for the canonical manifest excluding the `integrity` field. |

## Secure inbound adapter setup

Channel integrations are intentionally adapter-neutral. This keeps no third-party bot token in the control-plane database and avoids enabling a new public inbox before its trust boundary is known.

```text
1. Set a secret only in the deployment environment, e.g. TREX_CHAT_WEBHOOK_SECRET.
2. Create a disabled `webhook`, `telegram`, `slack`, or `discord` adapter using
   {"signing_secret_env":"TREX_CHAT_WEBHOOK_SECRET"}.
3. Register an external identity, bind it to an explicit low-privilege profile,
   then activate both the identity and adapter through Mission Control.
4. Send normalized JSON to /api/v1/channel-ingress/<adapter_id>/messages with
   X-Trex-Signature: sha256=<HMAC-SHA256(raw request body)>.
```

Inbound sessions are derived from adapter and external-subject hashes and then prefixed by the selected profile memory namespace. An external sender never selects a model, profile, session namespace, tool, or capability in its payload.

## Rollout and rollback

Deploy normally with the existing validation and install commands. The `syve_data` volume should be included in the existing backup workflow before a production rollout. To revert application code, deploy the previous Git revision or image. The 2.1 schema is additive, so a v2.0 runtime will ignore the new SQLite database; retain the volume to preserve audit history for a later re-upgrade.

If Mission Control needs to be disabled during incident response, set `PLATFORM_ENABLED=false` and restart Syve. The existing `/api/v1/runs`, `/api/v1/chat`, health, readiness, and memory endpoints remain available. Disable any channel adapter before rotation or investigation; its inbound route will fail closed while disabled.

## Deferred scope

This release deliberately does not provide shared-tenant authorization, autonomous outbound delivery, arbitrary executable capability code, package signing with public-key verification, or full distributed event federation. These controls require a separate multi-operator threat model, identity lifecycle, resource authorization, and operational review. The current design provides the audit, profile, approval, room, adapter, and pack primitives needed to add them without weakening the single-operator runtime.
