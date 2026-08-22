#!/usr/bin/env bash
# T-Rex Claw OS 2.0 - health-aware recovery check.
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="$SCRIPT_DIR/docker-compose.production.yml"
ENV_FILE="$SCRIPT_DIR/.env"
LOCK_FILE="${TMPDIR:-/tmp}/trex-autolife.lock"
DISK_WARNING_PERCENT="${DISK_WARNING_PERCENT:-85}"
ALERT_WEBHOOK_URL="${ALERT_WEBHOOK_URL:-}"

SERVICES=(traefik openclaw-syve openclaw-landing openclaw-control ollama qdrant n8n)

log() {
  printf '%s [trex-autolife] %s\n' "$(date -u +'%Y-%m-%dT%H:%M:%SZ')" "$*"
}

notify() {
  local message="$1"
  log "$message"
  if [[ -n "$ALERT_WEBHOOK_URL" ]]; then
    curl --fail --silent --show-error --max-time 10 \
      -H 'Content-Type: application/json' \
      --data "{\"text\":\"T-Rex Claw: ${message}\"}" \
      "$ALERT_WEBHOOK_URL" >/dev/null || log "WARN notification delivery failed"
  fi
}

compose() {
  docker compose --project-directory "$SCRIPT_DIR" --env-file "$ENV_FILE" -f "$COMPOSE_FILE" "$@"
}

container_health() {
  local container_id="$1"
  docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$container_id"
}

recover_service() {
  local service="$1"
  local container_id state health
  container_id="$(compose ps -q "$service" 2>/dev/null || true)"

  if [[ -z "$container_id" ]]; then
    notify "WARN ${service} has no container; reconciling service"
    compose up -d --no-deps "$service"
    return
  fi

  state="$(docker inspect --format '{{.State.Status}}' "$container_id" 2>/dev/null || echo unknown)"
  health="$(container_health "$container_id" 2>/dev/null || echo unknown)"

  if [[ "$state" == "running" && ( "$health" == "healthy" || "$health" == "none" ) ]]; then
    log "OK ${service} state=${state} health=${health}"
    return
  fi

  notify "WARN ${service} state=${state} health=${health}; restarting service"
  compose up -d --no-deps --force-recreate "$service"
}

check_resources() {
  local disk_usage
  disk_usage="$(df -P "$SCRIPT_DIR" | awk 'NR==2 {gsub(/%/, "", $5); print $5}')"
  if [[ "$disk_usage" =~ ^[0-9]+$ ]] && (( disk_usage >= DISK_WARNING_PERCENT )); then
    notify "WARN disk usage is ${disk_usage}%; pruning unused images and build cache (volumes preserved)"
    docker image prune --force
    docker builder prune --force
  fi
}

main() {
  if [[ ! -f "$ENV_FILE" ]]; then
    log "ERROR missing .env; refusing recovery"
    exit 2
  fi
  if ! command -v docker >/dev/null 2>&1; then
    log "ERROR docker is unavailable"
    exit 2
  fi

  exec 9>"$LOCK_FILE"
  if ! flock -n 9; then
    log "INFO another recovery check is already running; skipping"
    exit 0
  fi

  local service failures=0
  for service in "${SERVICES[@]}"; do
    if ! recover_service "$service"; then
      notify "ERROR recovery failed for ${service}"
      failures=$((failures + 1))
    fi
  done
  check_resources

  if (( failures > 0 )); then
    log "ERROR recovery completed with ${failures} failure(s)"
    exit 1
  fi
  log "OK all services reconciled"
}

main "$@"
