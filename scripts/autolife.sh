#!/bin/bash
# T-Rex Claw OS - Autolife Self-Healing Engine
# Monitors containers, auto-restarts failures, manages resources

SCRIPT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
COMPOSE_FILE="$SCRIPT_DIR/docker-compose.production.yml"
LOG_TAG="[Autolife]"
TIMESTAMP=$(date '+%Y-%m-%d %H:%M:%S')

CONTAINERS=(
    "trex-traefik"
    "trex-syve"
    "trex-landing"
    "trex-control"
    "trex-ollama"
    "trex-qdrant"
    "trex-n8n"
)

log() { echo "$TIMESTAMP $LOG_TAG $1"; }

check_and_heal() {
    local healthy=0
    local total=${#CONTAINERS[@]}

    for container in "${CONTAINERS[@]}"; do
        status=$(docker inspect -f '{{.State.Status}}' "$container" 2>/dev/null)
        if [ "$status" != "running" ]; then
            log "WARN: $container is $status - restarting..."
            docker start "$container" 2>/dev/null || true
            sleep 2
            new_status=$(docker inspect -f '{{.State.Status}}' "$container" 2>/dev/null)
            if [ "$new_status" = "running" ]; then
                log "OK: $container recovered."
                healthy=$((healthy + 1))
            else
                log "ERROR: $container failed to recover."
            fi
        else
            healthy=$((healthy + 1))
        fi
    done

    log "Health: $healthy/$total containers running."
}

check_resources() {
    DISK_USAGE=$(df / | tail -1 | awk '{print $5}' | tr -d '%')
    if [ "$DISK_USAGE" -gt 90 ]; then
        log "WARN: Disk usage at ${DISK_USAGE}% - cleaning Docker..."
        docker system prune -f --volumes 2>/dev/null || true
    fi
}

rotate_logs() {
    LOG_FILE="/var/log/trex-autolife.log"
    if [ -f "$LOG_FILE" ]; then
        LOG_SIZE=$(stat -f%z "$LOG_FILE" 2>/dev/null || stat -c%s "$LOG_FILE" 2>/dev/null || echo 0)
        if [ "$LOG_SIZE" -gt 10485760 ]; then
            mv "$LOG_FILE" "${LOG_FILE}.old"
            log "Log rotated."
        fi
    fi
}

check_and_heal
check_resources
rotate_logs
