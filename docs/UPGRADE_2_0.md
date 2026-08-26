# T-Rex Claw 2.0 Upgrade Guide

## Purpose

This release converts T-Rex Claw from a deployment demonstration into a bounded agent-runtime foundation. The upgrade prioritizes security, observability, reliability, testability, and explicit operational controls over unbounded automation.

## Upgrade outcomes

| Capability | Before | After |
| --- | --- | --- |
| Agent API | Untyped payloads forwarded directly to a selected model. | Validated run contract, transparent routing, bounded prompts/outputs/concurrency, local-model failures mapped to a service error, and per-run identifiers. |
| Memory | Connection status only; no write, retrieval, embedding, or isolation behavior. | Qdrant-backed semantic memory with local embeddings and mandatory `session_id` filtering. |
| API protection | No authentication or application rate limit. | Production requires a 32+-character `API_KEY`; protected routes enforce bearer or header authentication and application-level rate limiting. |
| Service exposure | Traefik, Syve, Ollama, Qdrant, n8n, landing, and control ports exposed on the host. | Only ingress ports 80/443 are public; administration ports bind to loopback and Ollama/Qdrant are internal-only. |
| Recovery | Root crontab and Docker-start checks with volume pruning. | systemd timer, health-aware Compose reconciliation, lock file, optional notifications, and non-destructive image/cache cleanup. |
| Verification | No automated tests or CI. | Ruff, pytest, lifecycle syntax checks, Compose rendering, and a GitHub Actions workflow. |

## Required operator actions

The legacy `.env` file is **not** compatible with 2.0. Start from `.env.template` and supply the following values before installation:

```bash
cp .env.template .env
chmod 600 .env
sudo bash install.sh generate-secrets
# Place the generated values in API_KEY, QDRANT_API_KEY, and N8N_ENCRYPTION_KEY.
sudo bash install.sh validate
```

Set `DOMAIN` to a public hostname pointing to the host and update `ACME_EMAIL`. The installer deliberately refuses placeholder domains and secrets. Install Docker Engine and the Docker Compose plugin from an operating-system trusted source before running the lifecycle commands.

## Breaking changes

| Previous behavior | 2.0 behavior | Migration consequence |
| --- | --- | --- |
| `POST /api/v1/chat` accepted a dictionary and returned a bare response string. | `POST /api/v1/runs` is the primary endpoint and returns a structured `AgentRunResponse`; `/chat` remains as a deprecated alias. | Update clients to call `/runs`, supply a `session_id`, and consume `run_id`, `agent`, `model`, and `latency_ms`. |
| `intent` was effectively the agent key. | `intent` is an enum: `auto`, `messaging`, `code`, `research`, or `task`. | Use one of the documented values; prefer `auto` only when transparent heuristics are acceptable. |
| The README claimed a dual LanceDB/Qdrant store. | Qdrant is the single durable semantic-memory store. | Do not expect a local LanceDB database or migrate data from `/tmp`. |
| Data volumes used the implicit `t-rex-claw_*` project prefix. | Compose declares the project name `trexclaw`, producing `trexclaw_*` volumes. | Back up legacy volumes before migration and import data deliberately if needed. |
| n8n basic-auth variables existed in the template. | n8n uses its normal authenticated setup and requires `N8N_ENCRYPTION_KEY`. | Complete n8n’s first-run owner setup through the HTTPS route. |
| Traefik dashboard was exposed on port 8080. | The dashboard is disabled. | Use server-side Compose and systemd status commands for operations. |

## Safe migration sequence

1. Capture a final legacy backup and record the existing image/model versions.
2. Stop the legacy stack while retaining volumes: `sudo bash install.sh stop`.
3. Review old Qdrant and n8n data separately; volume naming changes mean automatic reuse is not assumed.
4. Check out the 2.0 revision and create a fresh `.env` from the template.
5. Run `sudo bash install.sh validate` until it succeeds.
6. Deploy in a maintenance window with `sudo bash install.sh install`.
7. Verify `sudo bash install.sh status`, `sudo bash scripts/health-check.sh`, a health request, and an authenticated `/api/v1/runs` call.
8. Test backup creation and restoration on an isolated host before deleting the legacy volumes.

## Deferred roadmap

The release intentionally does **not** turn the static control page into an autonomous administration console. The next increment should introduce a separate, authenticated control-plane backend with role-based access, audit logs, idempotent job records, scoped credentials, and human approval for consequential actions. External tools or MCP servers should only be attached after each integration has a documented trust boundary and consent model. [1]

Agent evaluation should follow traces and real representative tasks. Add fixtures for routing accuracy, tool selection, prompt-injection resistance, memory isolation, latency, and task success before adding planner/worker loops or more specialists. [2] [3]

## References

[1] [Model Context Protocol Specification](https://modelcontextprotocol.io/specification/2026-07-28)

[2] [Anthropic, “Building Effective AI Agents”](https://www.anthropic.com/engineering/building-effective-agents)

[3] [OpenAI, “Agents SDK”](https://developers.openai.com/api/docs/guides/agents)
