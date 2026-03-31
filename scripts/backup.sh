#!/bin/bash
# T-Rex Claw OS - Backup Script
# Backs up Docker volumes and config files

set -e

SCRIPT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
BACKUP_DIR="${SCRIPT_DIR}/backups"
TIMESTAMP=$(date '+%Y%m%d_%H%M%S')
BACKUP_PATH="${BACKUP_DIR}/backup_${TIMESTAMP}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-7}"

log() { echo "[Backup] $1"; }

log "Starting backup..."
mkdir -p "$BACKUP_PATH"

# Backup config files
log "Backing up config files..."
cp "$SCRIPT_DIR/.env" "$BACKUP_PATH/.env" 2>/dev/null || true
cp "$SCRIPT_DIR/docker-compose.production.yml" "$BACKUP_PATH/" 2>/dev/null || true
cp -r "$SCRIPT_DIR/traefik" "$BACKUP_PATH/" 2>/dev/null || true

# Backup volumes
log "Backing up Docker volumes..."
for vol in t-rex-claw_qdrant_data t-rex-claw_n8n_data; do
    if docker volume inspect "$vol" &>/dev/null; then
        log "  Backing up $vol..."
        docker run --rm -v "${vol}:/source:ro" -v "${BACKUP_PATH}:/backup" alpine tar czf "/backup/${vol}.tar.gz" -C /source . 2>/dev/null || log "  WARN: Could not backup $vol"
    fi
done

# Compress
log "Compressing backup..."
cd "$BACKUP_DIR"
tar czf "backup_${TIMESTAMP}.tar.gz" "backup_${TIMESTAMP}" 2>/dev/null
rm -rf "$BACKUP_PATH"

# Cleanup old backups
log "Cleaning backups older than ${RETENTION_DAYS} days..."
find "$BACKUP_DIR" -name "backup_*.tar.gz" -mtime +${RETENTION_DAYS} -delete 2>/dev/null || true

FINAL_SIZE=$(du -sh "${BACKUP_DIR}/backup_${TIMESTAMP}.tar.gz" | cut -f1)
log "Backup complete: backup_${TIMESTAMP}.tar.gz ($FINAL_SIZE)"
