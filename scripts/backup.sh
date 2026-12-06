#!/usr/bin/env bash
# scripts/backup.sh — host wrapper around the junctura-backup container.
#
# Mirrors start.sh's pattern: source env/config.env, decrypt secrets via SOPS
# into the process environment (never to disk), then `docker compose run` the
# backup service from the `backup` profile.
#
# Usage:
#   ./scripts/backup.sh sync
#   ./scripts/backup.sh snapshot
#   ./scripts/backup.sh ls
#   ./scripts/backup.sh restore /backup/snapshots/junctura-<UTC>.tar.zst.age
#   ./scripts/backup.sh replicate rsync user@nas:/srv/junctura-backups/
#   ./scripts/backup.sh replicate s3 s3://my-bucket/junctura/
#
# The same image runs in CI without this wrapper — see
# docs/architecture/backup.md for the docker-run incantation.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

COMPOSE_FILES="-f compose-dev.yml"

# .env keeps DOCKER_UID/GID consistent across services
cat > .env <<EOF
DOCKER_UID=$(id -u)
DOCKER_GID=$(id -g)
USER=$(whoami)
EOF

set -a
source env/config.env
set +a

# Expand ~ in BACKUP_DIR (Compose doesn't do tilde expansion on its own).
BACKUP_DIR="${BACKUP_DIR/#\~/$HOME}"
export BACKUP_DIR
mkdir -p "$BACKUP_DIR"

export GPG_TTY=$(tty)
set -a
source <(sops --decrypt --input-type dotenv --output-type dotenv env/secrets.env.sops)
set +a

if [[ "${1:-}" == "build" ]]; then
    shift
    echo "→ building junctura-backup image"
    docker compose $COMPOSE_FILES --profile backup build junctura-backup
    [[ $# -eq 0 ]] && exit 0
fi

# `run --rm` exits with the container's exit code, so failures bubble up.
exec docker compose $COMPOSE_FILES --profile backup run --rm junctura-backup "$@"
