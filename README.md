# T-Rex Claw OS

**T-Rex Claw OS 2.0** is a local-first, production-oriented agent runtime. It pairs a bounded FastAPI orchestration service with local Ollama models, session-scoped Qdrant semantic memory, TLS ingress, workflow automation, and a health-aware recovery timer.

> **Design principle:** T-Rex Claw uses explicit routing and bounded single-turn agent runs before adding autonomous loops. This keeps specialist behavior observable, testable, and easier to secure. [1] [2]

## What changed in 2.0

The initial release demonstrated a useful visual stack but left important production controls as placeholders. Version 2.0 turns the Syve API into an actual validated agent runtime, removes exposed model/database ports, replaces insecure defaults, and adds test and delivery safeguards.

| Area | 2.0 behavior |
| --- | --- |
| **Agent orchestration** | Typed requests, explicit or deterministic specialist routing, per-run IDs, model bounds, concurrency limits, and graceful model-provider failures. |
| **Memory** | Durable Qdrant memory with local Ollama embeddings, opt-in writes, and mandatory session filtering on retrieval. |
| **Security** | API-key authentication in production, rate limits at ingress and application layers, TLS-only public routers, isolated internal services, and container hardening. |
| **Observability** | Structured request logs plus opt-in OpenTelemetry traces for agent runs and model calls; prompt and memory content are never exported by default. [3] |
| **Reliability** | Docker health checks, readiness checks, a systemd recovery timer, non-destructive disk cleanup, local log rotation, and integrity-checked backups. |
| **Delivery** | Linting, tests, shell syntax checks, and Compose rendering run in GitHub Actions for changes to `main`. |

## Architecture

```text
                                  Internet
                                     |
                         :80 redirect / :443 TLS
                                     |
                             [ Traefik ingress ]
                           /          |           \
                          /           |            \
                  Landing site      Syve API       n8n
                                    + control
                                      |
                       ┌──────────────┴──────────────┐
                       |       trex-internal         |
                       |  Ollama                 Qdrant
                       |  local models      semantic memory
                       └─────────────────────────────┘
```

Traefik is the only public ingress. Syve, landing, control, and n8n also expose **loopback-only** host ports for local recovery work; Ollama and Qdrant stay on the private Docker network. The Traefik dashboard is deliberately disabled.

| Service | Responsibility | Public exposure |
| --- | --- | --- |
| `traefik` | TLS termination, routing, headers, throttling, access logging | 80 and 443 only |
| `openclaw-syve` | Agent API, orchestration, memory retrieval, health endpoints | `api.<DOMAIN>` through Traefik; loopback port optional |
| `ollama` | Local chat and embedding inference | Private network only |
| `qdrant` | Durable vector memory | Private network only |
| `openclaw-landing` | Static product page | `<DOMAIN>` through Traefik |
| `openclaw-control` | Static control-center interface | `control.<DOMAIN>` through Traefik |
| `n8n` | Workflow automation | `n8n.<DOMAIN>` through Traefik |

> The existing control-center page is intentionally **not** an unauthenticated remote administration plane. Container restart, backup, and update actions are kept in the server-side lifecycle commands until a separately reviewed, approval-gated control plane is introduced.

## Prerequisites

A production deployment needs a Linux server with systemd, Docker Engine, the Docker Compose plugin, a public DNS hostname, and inbound TCP ports 80 and 443. Local models can be resource intensive; choose model sizes that fit the host memory and expected concurrency.

Docker is **not** installed by this repository. Install it using your operating system’s verified package instructions before continuing. This removes the previous installer’s remote-pipe bootstrap behavior.

## Secure installation

Clone the project, create a private configuration file, and generate three unique secrets.

```bash
git clone https://github.com/Mr-Process/t-rex-claw.git
cd t-rex-claw
cp .env.template .env
chmod 600 .env
sudo bash install.sh generate-secrets
```

Copy the generated values into `.env`, set `DOMAIN` to a hostname that already resolves to this server, set a valid `ACME_EMAIL`, and replace every `REPLACE_ME` value. Keep `ENVIRONMENT=production` for a public deployment.

```bash
sudo bash install.sh validate
sudo bash install.sh install
```

The validation command verifies mandatory secrets, disallows placeholder and localhost domains, checks Docker availability, and renders the Compose configuration before anything is started. The installation then builds Syve, starts the stack, downloads only the enabled models, and enables the system recovery timer.

| Required `.env` setting | Purpose |
| --- | --- |
| `DOMAIN` and `ACME_EMAIL` | TLS routing and Let’s Encrypt account registration. |
| `API_KEY` | Protects Syve’s non-health API routes. Use at least 32 random URL-safe characters. |
| `QDRANT_API_KEY` | Authenticates Syve to the private Qdrant service. |
| `N8N_ENCRYPTION_KEY` | Protects n8n’s stored credentials. |
| `MESSAGING_MODEL`, `CODE_MODEL`, `RESEARCH_MODEL`, `TASK_MODEL`, `EMBEDDING_MODEL` | The local models installed and selected for specialist work and embeddings. |
| `CORS_ORIGINS` | Comma-separated browser origins allowed to call Syve directly; leave empty for server-to-server-only use. |

## Agent runtime

Syve supports four specialists. Callers can choose one explicitly or send `"auto"` for transparent keyword-based routing. This keeps cost, model selection, and responsibilities explicit instead of hiding an unbounded multi-agent loop. [1]

| Intent | Default model | Scope |
| --- | --- | --- |
| `messaging` | `qwen2.5:7b` | Direct, factual conversational assistance. |
| `code` | `deepseek-coder-v2` | Code analysis and implementation guidance. |
| `research` | `llama3:8b` | Structured research and knowledge synthesis. |
| `task` | `mistral-nemo` | Bounded plans with acceptance criteria and risks. |

Memory is **explicit**. A client may attach up to ten memory items to a run; each is embedded locally and stored under the supplied `session_id`. Retrieval is filtered by that same session ID, so one session’s context is not returned to another. Retrieved text is marked as untrusted reference material before it is placed in a model prompt.

### API reference

`GET /api/v1/health` and `GET /api/v1/ready` are operational endpoints. All other Syve API routes require `Authorization: Bearer <API_KEY>` or `X-API-Key: <API_KEY>` whenever `API_KEY` is configured; production will not start without it.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/api/v1/health` | Liveness signal with version and uptime. |
| `GET` | `/api/v1/ready` | Memory dependency readiness signal. |
| `GET` | `/api/v1/agents` | Specialist metadata. |
| `GET` | `/api/v1/memory/stats` | Memory collection health and point count. |
| `GET` | `/api/v1/system/stats` | Authenticated container host telemetry. |
| `POST` | `/api/v1/runs` | Execute one validated, bounded agent turn. |
| `POST` | `/api/v1/chat` | Deprecated compatibility alias for `/runs`. |

```bash
curl --request POST "https://api.${DOMAIN}/api/v1/runs" \
  --header "Authorization: Bearer ${API_KEY}" \
  --header "Content-Type: application/json" \
  --data '{
    "intent": "task",
    "session_id": "release-planning",
    "prompt": "Create a practical production release checklist.",
    "memory": [{"content": "The team deploys on Fridays.", "metadata": {"source": "operator"}}]
  }'
```

Each completed run returns its `run_id`, selected agent, selected model, latency, retrieved-memory count, finish reason, and response text. The service limits prompt size, concurrent runs, model output tokens, model timeout, and requests per minute through `.env`.

## Operations

| Command | Result |
| --- | --- |
| `sudo bash install.sh validate` | Validate configuration before deployment or update. |
| `sudo bash install.sh status` | Show Compose and system recovery timer status. |
| `sudo bash install.sh restart` | Reconcile the running stack without deleting data. |
| `sudo bash install.sh update` | Pull configured image tags and enabled models, then reconcile services. Review release notes first. |
| `sudo bash install.sh logs` | Follow the most recent service logs. |
| `sudo bash install.sh backup` | Archive configuration plus Qdrant, n8n, and Syve state; writes a SHA-256 checksum. |
| `sudo bash install.sh stop` | Stop containers while retaining persistent volumes. |
| `sudo bash install.sh uninstall` | Remove containers after an explicit `REMOVE` confirmation. Add `--purge-data` only when permanent deletion is intended. |

The systemd timer runs `scripts/autolife.sh` every minute. It checks Docker state and container health, reconciles only unhealthy or absent services, prevents concurrent runs with a file lock, and prunes unused images/build cache only after a disk threshold is reached. It does **not** prune volumes.

To protect secret-bearing archives, set `BACKUP_ENCRYPTION_RECIPIENT` in the root environment before running a backup; the script will encrypt the archive with GPG. Otherwise, move the unencrypted archive and its checksum to a protected destination immediately.

## Observability and evaluation

Set `TELEMETRY_ENABLED=true` and an `OTEL_EXPORTER_OTLP_ENDPOINT` to export traces. Syve emits `invoke_agent` and nested `chat` spans with model, agent, duration, completion reason, and memory-count metadata. OpenTelemetry’s GenAI semantic conventions provide a portable format for model and tool telemetry. [3]

Prompt content, model completions, memory text, tool arguments, and tool results are **not** emitted. This privacy-first default matters because diagnostic traces may be shipped to a third-party backend.

The repository includes fast unit tests for the API liveness contract, model routing, memory context boundaries, and production-secret validation. Add representative task fixtures and success criteria before expanding agent autonomy; agent quality improves through trace-guided evaluation, not by adding specialists blindly. [1] [2]

```bash
cd services/syve
python -m pip install -r requirements-dev.txt
ruff check .
pytest -q
```

## Security notes

The agent runtime treats model input, memory, and tool-like descriptions as untrusted data. Public tools and external integrations should be added only behind explicit authorization, scoped credentials, audit trails, and approval checkpoints. MCP similarly requires consent, access controls, and caution around arbitrary tool execution. [4]

Before a production rollout, pin each external image to a reviewed immutable digest, restrict the host firewall to ports 80 and 443, store `.env` outside backups unless encrypted, and complete a restore drill using a non-production host.

## Project layout

```text
services/syve/        Agent API, memory store, auth, telemetry, and tests
traefik/              TLS ingress and security middleware
scripts/              Health, recovery, and backup lifecycle helpers
systemd/              Recovery service and timer templates
.github/workflows/    Continuous-integration quality gate
docs/                 Architecture and upgrade records
```

## References

[1] [Anthropic, “Building Effective AI Agents”](https://www.anthropic.com/engineering/building-effective-agents)

[2] [OpenAI, “Agents SDK”](https://developers.openai.com/api/docs/guides/agents)

[3] [OpenTelemetry, “Inside the LLM Call: GenAI Observability with OpenTelemetry”](https://opentelemetry.io/blog/2026/genai-observability/)

[4] [Model Context Protocol Specification](https://modelcontextprotocol.io/specification/2026-07-28)

## License

This project is released under the [MIT License](LICENSE).
