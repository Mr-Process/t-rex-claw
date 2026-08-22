#!/usr/bin/env bash
# T-Rex Claw OS 2.0 - non-invasive stack verification.
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="$SCRIPT_DIR/docker-compose.production.yml"
ENV_FILE="$SCRIPT_DIR/.env"
SERVICES=(traefik openclaw-syve openclaw-landing openclaw-control ollama qdrant n8n)
FAILURES=0

compose() {
  docker compose --project-directory "$SCRIPT_DIR" --env-file "$ENV_FILE" -f "$COMPOSE_FILE" "$@"
}

report() {
  local level="$1" message="$2"
  printf '[%s] %s\n' "$level" "$message"
}

check_service() {
  local service="$1" container_id state health
  container_id="$(compose ps -q "$service" 2>/dev/null || true)"
  if [[ -z "$container_id" ]]; then
    report FAIL "$service has no container"
    FAILURES=$((FAILURES + 1))
    return
  fi

  state="$(docker inspect --format '{{.State.Status}}' "$container_id")"
  health="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$container_id")"
  if [[ "$state" != "running" || "$health" == "unhealthy" ]]; then
    report FAIL "$service state=${state} health=${health}"
    FAILURES=$((FAILURES + 1))
  else
    report OK "$service state=${state} health=${health}"
  fi
}

check_endpoint() {
  local label="$1" service="$2" command="$3"
  if compose exec -T "$service" sh -c "$command" >/dev/null 2>&1; then
    report OK "$label endpoint responded"
  else
    report FAIL "$label endpoint did not respond"
    FAILURES=$((FAILURES + 1))
  fi
}

main() {
  [[ -f "$ENV_FILE" ]] || { report FAIL "missing .env"; exit 2; }
  command -v docker >/dev/null 2>&1 || { report FAIL "docker is unavailable"; exit 2; }

  local service
  for service in "${SERVICES[@]}"; do
    check_service "$service"
  done

  # Internal checks run inside their private network. No database or model port
  # is exposed on the host merely to support health verification.
  check_endpoint "Syve" "openclaw-syve" "curl --fail --silent http://localhost:8000/api/v1/health"
  check_endpoint "Qdrant" "qdrant" "wget --spider --quiet http://localhost:6333/healthz"
  check_endpoint "Ollama" "ollama" "ollama list"

  if (( FAILURES > 0 )); then
    report FAIL "health check completed with ${FAILURES} failure(s)"
    exit 1
  fi
  report OK "all T-Rex Claw checks passed"
}

main "$@"
