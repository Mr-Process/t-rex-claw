#!/usr/bin/env bash
# T-Rex Claw OS 2.0 - configuration and durable-state backup.
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKUP_DIR="${BACKUP_DIR:-$SCRIPT_DIR/backups}"
TIMESTAMP="$(date -u +'%Y%m%dT%H%M%SZ')"
STAGING_PATH="${BACKUP_DIR}/trexclaw_${TIMESTAMP}"
ARCHIVE_PATH="${BACKUP_DIR}/trexclaw_${TIMESTAMP}.tar.gz"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-7}"
BACKUP_ENCRYPTION_RECIPIENT="${BACKUP_ENCRYPTION_RECIPIENT:-}"
VOLUMES=(trexclaw_qdrant_data trexclaw_n8n_data trexclaw_syve_data)

log() {
  printf '%s [trex-backup] %s\n' "$(date -u +'%Y-%m-%dT%H:%M:%SZ')" "$*"
}

backup_volume() {
  local volume="$1"
  if ! docker volume inspect "$volume" >/dev/null 2>&1; then
    log "WARN volume ${volume} does not exist; skipping"
    return
  fi
  log "Archiving ${volume}"
  docker run --rm \
    --volume "${volume}:/source:ro" \
    --volume "${STAGING_PATH}:/backup" \
    alpine:3.20 \
    tar czf "/backup/${volume}.tar.gz" -C /source .
}

main() {
  command -v docker >/dev/null 2>&1 || { log "ERROR docker is unavailable"; exit 2; }
  [[ -f "$SCRIPT_DIR/.env" ]] || { log "ERROR missing .env"; exit 2; }

  umask 077
  mkdir -p "$STAGING_PATH/config"
  chmod 700 "$BACKUP_DIR" "$STAGING_PATH"

  log "Saving deployment configuration"
  cp "$SCRIPT_DIR/.env" "$STAGING_PATH/config/.env"
  cp "$SCRIPT_DIR/docker-compose.production.yml" "$STAGING_PATH/config/"
  cp -a "$SCRIPT_DIR/traefik" "$STAGING_PATH/config/"
  cp -a "$SCRIPT_DIR/systemd" "$STAGING_PATH/config/"

  local volume
  for volume in "${VOLUMES[@]}"; do
    backup_volume "$volume"
  done

  log "Creating archive"
  tar czf "$ARCHIVE_PATH" -C "$BACKUP_DIR" "$(basename "$STAGING_PATH")"
  sha256sum "$ARCHIVE_PATH" > "${ARCHIVE_PATH}.sha256"
  rm -rf "$STAGING_PATH"

  if [[ -n "$BACKUP_ENCRYPTION_RECIPIENT" ]]; then
    command -v gpg >/dev/null 2>&1 || { log "ERROR gpg is required for encrypted backups"; exit 2; }
    gpg --batch --yes --encrypt --recipient "$BACKUP_ENCRYPTION_RECIPIENT" "$ARCHIVE_PATH"
    rm -f "$ARCHIVE_PATH"
    log "Encrypted archive created: ${ARCHIVE_PATH}.gpg"
  else
    log "WARN archive is not encrypted; configure BACKUP_ENCRYPTION_RECIPIENT to encrypt secret-bearing backups"
  fi

  find "$BACKUP_DIR" -type f \( -name 'trexclaw_*.tar.gz' -o -name 'trexclaw_*.tar.gz.gpg' -o -name 'trexclaw_*.sha256' \) \
    -mtime "+${RETENTION_DAYS}" -delete
  log "Backup complete"
}

main "$@"
