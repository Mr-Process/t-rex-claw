#!/usr/bin/env bash
# T-Rex Claw OS 2.0 - validated lifecycle management.
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMPOSE_FILE="$SCRIPT_DIR/docker-compose.production.yml"
ENV_FILE="$SCRIPT_DIR/.env"
SYSTEMD_DIR="/etc/systemd/system"
SERVICE_NAME="trex-autolife.service"
TIMER_NAME="trex-autolife.timer"

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

log() { printf '%b[T-Rex]%b %s\n' "$GREEN" "$NC" "$*"; }
warn() { printf '%b[WARN]%b %s\n' "$YELLOW" "$NC" "$*"; }
fail() { printf '%b[ERROR]%b %s\n' "$RED" "$NC" "$*" >&2; exit 1; }

compose() {
  docker compose --project-directory "$SCRIPT_DIR" --env-file "$ENV_FILE" -f "$COMPOSE_FILE" "$@"
}

require_root() {
  [[ "${EUID}" -eq 0 ]] || fail "Run this command as root, for example: sudo bash install.sh $1"
}

read_env() {
  local key="$1"
  [[ -f "$ENV_FILE" ]] || return 0
  awk -F= -v key="$key" '$1 == key {sub(/^[^=]*=/, ""); value=$0} END {print value}' "$ENV_FILE" | tr -d '\r'
}

require_value() {
  local key="$1" value
  value="$(read_env "$key")"
  [[ -n "$value" ]] || fail "$key must be set in .env"
  [[ "$value" != *"REPLACE_ME"* && "$value" != "changeme" && "$value" != "admin@example.com" ]] || \
    fail "$key still contains a placeholder value"
}

check_prerequisites() {
  command -v docker >/dev/null 2>&1 || fail "Docker Engine is required. Install it using your operating system's package manager, then rerun this command."
  docker compose version >/dev/null 2>&1 || fail "Docker Compose plugin is required. Install the Docker Compose plugin, then rerun this command."
  docker info >/dev/null 2>&1 || fail "Docker daemon is not running or is not accessible."
}

setup_env() {
  if [[ ! -f "$ENV_FILE" ]]; then
    cp "$SCRIPT_DIR/.env.template" "$ENV_FILE"
    chmod 600 "$ENV_FILE"
    warn "Created .env with placeholders. Populate it, then run: sudo bash install.sh validate"
  fi
}

validate_config() {
  [[ -f "$ENV_FILE" ]] || fail "Missing .env. Run: cp .env.template .env"

  local domain
  domain="$(read_env DOMAIN)"
  [[ "$domain" =~ ^[A-Za-z0-9][A-Za-z0-9.-]*[A-Za-z0-9]$ ]] || fail "DOMAIN must be a valid public hostname"
  [[ "$domain" != "localhost" && "$domain" != *.example.com ]] || fail "DOMAIN must not use a localhost or example.com placeholder"

  require_value ACME_EMAIL
  require_value API_KEY
  require_value QDRANT_API_KEY
  require_value N8N_ENCRYPTION_KEY

  local secret
  for secret in API_KEY QDRANT_API_KEY N8N_ENCRYPTION_KEY; do
    [[ "$(read_env "$secret")" =~ ^[A-Za-z0-9_-]{32,}$ ]] || \
      fail "$secret must contain at least 32 URL-safe characters"
  done

  check_prerequisites
  compose config --quiet
  log "Configuration is valid."
}

setup_dirs() {
  mkdir -p "$SCRIPT_DIR/data/acme"
  touch "$SCRIPT_DIR/data/acme/acme.json"
  chmod 600 "$SCRIPT_DIR/data/acme/acme.json"
}

start_services() {
  compose up -d --build --remove-orphans
  log "Services started."
}

pull_models() {
  local model attempts
  local -a models=()
  local -A seen=()
  for key in MESSAGING_MODEL CODE_MODEL RESEARCH_MODEL TASK_MODEL EMBEDDING_MODEL; do
    model="$(read_env "$key")"
    [[ -n "$model" ]] || continue
    if [[ -z "${seen[$model]:-}" ]]; then
      models+=("$model")
      seen[$model]=1
    fi
  done

  log "Waiting for local model service..."
  for attempts in {1..30}; do
    if compose exec -T ollama ollama list >/dev/null 2>&1; then
      break
    fi
    sleep 2
  done
  (( attempts <= 30 )) || fail "Ollama did not become ready within 60 seconds."

  for model in "${models[@]}"; do
    log "Pulling model: $model"
    compose exec -T ollama ollama pull "$model"
  done
}

install_timer() {
  install -Dm644 "$SCRIPT_DIR/systemd/trex-autolife.service" "$SYSTEMD_DIR/$SERVICE_NAME"
  install -Dm644 "$SCRIPT_DIR/systemd/trex-autolife.timer" "$SYSTEMD_DIR/$TIMER_NAME"
  sed -i "s|@PROJECT_DIR@|$SCRIPT_DIR|g" "$SYSTEMD_DIR/$SERVICE_NAME"
  chmod +x "$SCRIPT_DIR/scripts/autolife.sh" "$SCRIPT_DIR/scripts/health-check.sh" "$SCRIPT_DIR/scripts/backup.sh"
  systemctl daemon-reload
  systemctl enable --now "$TIMER_NAME"
  log "Recovery timer installed: systemctl status $TIMER_NAME"
}

show_status() {
  compose ps
  printf '\nPublic endpoints are available through Traefik at:\n'
  printf '  https://%s\n  https://api.%s/docs (development only)\n  https://control.%s\n  https://n8n.%s\n' \
    "$(read_env DOMAIN)" "$(read_env DOMAIN)" "$(read_env DOMAIN)" "$(read_env DOMAIN)"
  printf '\nLocal administration ports bind to 127.0.0.1 only.\n'
}

do_install() {
  require_root install
  setup_env
  validate_config
  setup_dirs
  start_services
  pull_models
  install_timer
  show_status
}

do_validate() {
  validate_config
}

do_status() {
  check_prerequisites
  [[ -f "$ENV_FILE" ]] || fail "Missing .env"
  compose ps
  systemctl --no-pager --full status "$TIMER_NAME" || true
}

do_stop() {
  require_root stop
  check_prerequisites
  compose down
  log "Services stopped; persistent data volumes were retained."
}

do_restart() {
  require_root restart
  validate_config
  start_services
  show_status
}

do_update() {
  require_root update
  validate_config
  compose pull
  start_services
  pull_models
  log "Images and enabled models updated. Review release notes before production updates."
}

do_logs() {
  check_prerequisites
  compose logs --follow --tail=100
}

do_backup() {
  require_root backup
  "$SCRIPT_DIR/scripts/backup.sh"
}

do_uninstall() {
  require_root uninstall
  local purge_data="${1:-}"
  warn "This stops T-Rex Claw and removes containers. Persistent volumes remain unless --purge-data is supplied."
  read -r -p "Type REMOVE to continue: " confirmation
  [[ "$confirmation" == "REMOVE" ]] || { log "Cancelled."; return; }
  if [[ "$purge_data" == "--purge-data" ]]; then
    compose down --volumes
  else
    compose down
  fi
  systemctl disable --now "$TIMER_NAME" 2>/dev/null || true
  rm -f "$SYSTEMD_DIR/$SERVICE_NAME" "$SYSTEMD_DIR/$TIMER_NAME"
  systemctl daemon-reload
  log "Uninstall complete."
}

do_generate_secrets() {
  command -v openssl >/dev/null 2>&1 || fail "openssl is required to generate secrets"
  printf 'API_KEY=%s\nQDRANT_API_KEY=%s\nN8N_ENCRYPTION_KEY=%s\n' \
    "$(openssl rand -base64 48 | tr -d '=+/' | cut -c1-48)" \
    "$(openssl rand -base64 48 | tr -d '=+/' | cut -c1-48)" \
    "$(openssl rand -base64 48 | tr -d '=+/' | cut -c1-48)"
}

case "${1:-install}" in
  install) do_install ;;
  validate) do_validate ;;
  status) do_status ;;
  stop) do_stop ;;
  restart) do_restart ;;
  update) do_update ;;
  logs) do_logs ;;
  backup) do_backup ;;
  uninstall) do_uninstall "${2:-}" ;;
  generate-secrets) do_generate_secrets ;;
  *)
    cat <<'USAGE'
Usage: sudo bash install.sh <command>

Commands:
  install            Validate configuration, build, start, download enabled models, and enable recovery
  validate           Validate .env and Docker Compose configuration
  status             Show service and recovery timer status
  stop | restart     Manage the running stack
  update             Pull configured image tags and enabled models, then reconcile services
  logs               Follow service logs
  backup             Create an encrypted-ready local backup archive
  uninstall [--purge-data]
  generate-secrets   Print three cryptographically strong configuration secrets
USAGE
    exit 1
    ;;
esac
