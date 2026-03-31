#!/bin/bash
set -e

# ============================================
# T-Rex Claw OS - Master Installer
# ============================================

GREEN='\033[0;32m'
CYAN='\033[0;36m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
NC='\033[0m'
BOLD='\033[1m'

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
COMPOSE_FILE="$SCRIPT_DIR/docker-compose.production.yml"
ENV_FILE="$SCRIPT_DIR/.env"
AUTOLIFE="$SCRIPT_DIR/scripts/autolife.sh"

banner() {
    echo -e "${GREEN}"
    echo "  _____ ____            _____ _"
    echo " |_   _|  _ \\ _____  _/ ____| | __ ___      __"
    echo "   | | | |_) / _ \\ \\/ / |    | |/ _\` \\ \\ /\\ / /"
    echo "   | | |  _ <  __/>  <| |____| | (_| |\\ V  V /"
    echo "   |_| |_| \\_\\___/_/\\_\\\\_____|_|\\__,_| \\_/\\_/"
    echo ""
    echo -e "  ${CYAN}Production Deployment System v1.0.0${NC}"
    echo ""
}

log() { echo -e "${GREEN}[T-Rex]${NC} $1"; }
warn() { echo -e "${YELLOW}[WARN]${NC} $1"; }
err() { echo -e "${RED}[ERROR]${NC} $1"; exit 1; }

check_root() {
    if [ "$EUID" -ne 0 ]; then
        err "Please run as root: sudo bash install.sh"
    fi
}

check_deps() {
    log "Checking dependencies..."
    if ! command -v docker &>/dev/null; then
        log "Installing Docker..."
        curl -fsSL https://get.docker.com | bash
        systemctl enable docker && systemctl start docker
        log "Docker installed."
    else
        log "Docker found: $(docker --version)"
    fi

    if ! command -v docker-compose &>/dev/null && ! docker compose version &>/dev/null; then
        log "Installing Docker Compose..."
        COMPOSE_VERSION=$(curl -s https://api.github.com/repos/docker/compose/releases/latest | grep tag_name | cut -d '"' -f4)
        curl -fsSL "https://github.com/docker/compose/releases/download/${COMPOSE_VERSION}/docker-compose-$(uname -s)-$(uname -m)" -o /usr/local/bin/docker-compose
        chmod +x /usr/local/bin/docker-compose
        log "Docker Compose installed."
    else
        log "Docker Compose found."
    fi
}

setup_env() {
    if [ ! -f "$ENV_FILE" ]; then
        log "Creating .env from template..."
        cp "$SCRIPT_DIR/.env.template" "$ENV_FILE"
        warn "Edit .env to set your domain and passwords: nano $ENV_FILE"
    else
        log ".env already exists, skipping."
    fi
}

setup_dirs() {
    log "Creating data directories..."
    mkdir -p "$SCRIPT_DIR/data/acme"
    chmod 600 "$SCRIPT_DIR/data/acme" 2>/dev/null || true
}

build_services() {
    log "Building and starting all 7 containers..."
    cd "$SCRIPT_DIR"
    if docker compose version &>/dev/null; then
        docker compose -f docker-compose.production.yml --env-file .env up -d --build
    else
        docker-compose -f docker-compose.production.yml --env-file .env up -d --build
    fi
    log "All containers started."
}

pull_models() {
    log "Pulling Ollama models (this may take a while)..."
    local models=("qwen2.5:7b" "deepseek-coder-v2" "llama3:8b" "mistral-nemo")
    for model in "${models[@]}"; do
        log "Pulling $model..."
        docker exec trex-ollama ollama pull "$model" 2>/dev/null || warn "Could not pull $model (Ollama may still be starting)"
    done
    log "Model downloads complete."
}

setup_autolife() {
    log "Setting up Autolife self-healing daemon..."
    chmod +x "$AUTOLIFE"
    chmod +x "$SCRIPT_DIR/scripts/health-check.sh"
    chmod +x "$SCRIPT_DIR/scripts/backup.sh"

    CRON_ENTRY="* * * * * $AUTOLIFE >> /var/log/trex-autolife.log 2>&1"
    (crontab -l 2>/dev/null | grep -v "autolife.sh"; echo "$CRON_ENTRY") | crontab -
    log "Autolife cron installed (runs every minute)."
}

show_status() {
    echo ""
    log "${BOLD}T-Rex Claw OS is running!${NC}"
    echo ""
    echo -e "  ${CYAN}Landing Page:${NC}    http://localhost:3000"
    echo -e "  ${CYAN}API Dashboard:${NC}   http://localhost:8000"
    echo -e "  ${CYAN}Control Center:${NC}  http://localhost:8081"
    echo -e "  ${CYAN}Traefik:${NC}         http://localhost:8080"
    echo -e "  ${CYAN}N8N:${NC}             http://localhost:5678"
    echo -e "  ${CYAN}Qdrant:${NC}          http://localhost:6333"
    echo -e "  ${CYAN}Ollama:${NC}          http://localhost:11434"
    echo ""
    echo -e "  ${GREEN}Manage:${NC}  sudo bash install.sh [status|restart|stop|logs|uninstall]"
    echo ""
}

do_status() {
    banner
    log "Container Status:"
    cd "$SCRIPT_DIR"
    if docker compose version &>/dev/null; then
        docker compose -f docker-compose.production.yml ps
    else
        docker-compose -f docker-compose.production.yml ps
    fi
}

do_stop() {
    log "Stopping all containers..."
    cd "$SCRIPT_DIR"
    if docker compose version &>/dev/null; then
        docker compose -f docker-compose.production.yml down
    else
        docker-compose -f docker-compose.production.yml down
    fi
    log "All containers stopped."
}

do_restart() {
    do_stop
    build_services
    show_status
}

do_logs() {
    cd "$SCRIPT_DIR"
    if docker compose version &>/dev/null; then
        docker compose -f docker-compose.production.yml logs -f --tail=50
    else
        docker-compose -f docker-compose.production.yml logs -f --tail=50
    fi
}

do_uninstall() {
    warn "This will remove all containers and volumes."
    read -p "Are you sure? (y/N): " confirm
    if [ "$confirm" = "y" ] || [ "$confirm" = "Y" ]; then
        do_stop
        docker volume rm t-rex-claw_ollama_data t-rex-claw_qdrant_data t-rex-claw_n8n_data 2>/dev/null || true
        crontab -l 2>/dev/null | grep -v "autolife.sh" | crontab -
        log "Uninstall complete."
    else
        log "Cancelled."
    fi
}

do_install() {
    banner
    check_root
    check_deps
    setup_env
    setup_dirs
    build_services
    pull_models
    setup_autolife
    show_status
}

case "${1:-install}" in
    install)   do_install ;;
    status)    do_status ;;
    stop)      do_stop ;;
    restart)   do_restart ;;
    logs)      do_logs ;;
    uninstall) do_uninstall ;;
    *)
        echo "Usage: sudo bash install.sh [install|status|stop|restart|logs|uninstall]"
        exit 1
        ;;
esac
