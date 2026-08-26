# Security Policy

## Supported version

Security fixes are maintained on the current `main` branch, beginning with the 2.0 runtime architecture. Deployments should pull reviewed releases or commits, validate `.env`, and run the complete verification workflow before updates.

## Reporting a vulnerability

Do **not** open a public issue for a suspected vulnerability, credential exposure, or exploit path. Use the repository’s private GitHub security advisory reporting flow, including a concise reproduction path, affected revision, expected impact, and any suggested mitigation. The report should never contain production keys, user memory, prompt content, or exported telemetry.

## Deployment requirements

Production deployments must use unique values for `API_KEY`, `QDRANT_API_KEY`, and `N8N_ENCRYPTION_KEY`; use an HTTPS domain that resolves to the host; and restrict network ingress to ports 80 and 443. Do not commit `.env`, backup archives, OpenTelemetry payloads containing content, or TLS material.

Qdrant and Ollama are private services by design. They must not be published directly through a host port or a new reverse-proxy router without a separate authenticated access design and threat review.

## Agent and integration boundaries

Syve treats user prompts and retrieved memory as untrusted data. The current runtime has no direct shell, file-system, browser, database-mutation, or external-MCP tools. Any future tool capability must define its credential scope, input contract, output validation, rate limits, audit events, timeout, user consent requirements, and a human-approval policy for consequential actions.

## Supply chain and operations

Review and pin deployment images to immutable digests before production releases. Run `ruff check .`, `pytest -q`, lifecycle shell checks, and Compose rendering in CI for every change. Test backup restoration in an isolated environment before relying on it for recovery.
