#!/usr/bin/env bash
# start.sh — start or restart the junctura stack
#
# Usage:
#   ./start.sh [vllm] [up|restart|build|down]
#
# Prerequisites:
#   - SOPS installed (https://github.com/getsops/sops/releases)
#   - GPG key matching .sops.yaml fingerprint available in keyring
#   - env/secrets.env.sops exists (encrypt with: sops --encrypt env/secrets.env > env/secrets.env.sops)
#   - env/config.env exists (committed; edit placeholders for your deployment)

set -euo pipefail

COMPOSE_FILES="-f compose-dev.yml -f docker-compose.monitoring.yml"

# ── Regenerate .env from current user ────────────────────────────────────────
# Always written fresh so it stays correct if the script is run by a
# different user or after a UID change.
cat > .env << EOF
DOCKER_UID=$(id -u)
DOCKER_GID=$(id -g)
USER=$(whoami)
EOF
echo "✓ .env written (UID=$(id -u), GID=$(id -g), USER=$(whoami))"

# ── Source config (not secret — safe to source directly) ─────────────────────
set -a
source env/config.env
set +a
echo "✓ config loaded"

# ── Decrypt and source secrets ──────────────────────────────────────────────
# Decrypt to a local variable first so a sops failure (missing passphrase,
# truncated file, no TTY) aborts the script. `source <(sops …)` would hide
# the non-zero exit from `set -e`, causing the stack to start with blank
# env and fail opaquely downstream.
# GPG_TTY lets gpg-agent prompt pinentry in a terminal when the cache is cold.
export GPG_TTY=$(tty)
if ! secrets="$(sops --decrypt --input-type dotenv --output-type dotenv env/secrets.env.sops)"; then
    echo "✗ sops decrypt failed — aborting. Pre-warm the agent with:" >&2
    echo "    sops --decrypt --input-type dotenv --output-type dotenv env/secrets.env.sops > /dev/null" >&2
    exit 1
fi
set -a
eval "$secrets"
set +a
unset secrets
echo "✓ secrets loaded"

# ── Decrypt yt-dlp cookies into a host tmpfs *directory* ────────────────────
# COOKIES_HOST_PATH is a directory holding .cookies — not a bare file.
# compose-dev.yml bind-mounts the directory, not the file. $XDG_RUNTIME_DIR
# (/run/user/$UID, user-owned tmpfs) is cleared on logout/reboot, and when a
# bind source is missing Docker auto-recreates it as a directory. Over the
# old *file* mount that directory-onto-file collision killed
# junctura-extractor with Exited(127) and crash-looped it under
# `restart: unless-stopped` (silent multi-day outages). Mounting a
# directory makes that auto-creation non-fatal (empty dir instead of a
# dead container), and the inode-preserving rewrite below makes a plain
# ./start.sh actually repopulate cookies for an already-running or
# dockerd-reused container — no forced recreate needed. /tmp is the
# fallback only if XDG_RUNTIME_DIR is unset.
COOKIES_HOST_PATH="${XDG_RUNTIME_DIR:-/tmp}/junctura-cookies"
# Preserve the directory *inode* across runs. A container that already
# bind-mounts this dir (e.g. auto-restarted by dockerd before start.sh
# re-runs — `docker compose up -d` won't recreate it, the spec is
# unchanged) pins its mount to the inode the dir had at container start.
# `rm -rf` + `mkdir` would hand it a brand-new inode the running
# container never sees → silently empty cookies dir → yt-dlp runs
# cookieless. Same inode-pinning rule as bind-mounted files (see
# docs/operational-gotchas.md): mutate contents in place, never swap the
# inode. So: `mkdir -p` is idempotent (keeps the existing inode, incl. a
# Docker-auto-created stub — same path, same inode, file becomes visible
# in the running container); only a stale *regular file* here (the
# pre-dir-mount layout) is removed so mkdir can take its place; the
# `.cookies` file is then truncate-written in place by the `>` redirect.
[[ -e "$COOKIES_HOST_PATH" && ! -d "$COOKIES_HOST_PATH" ]] && rm -f "$COOKIES_HOST_PATH"
# Detect a Docker-auto-created stub owned by root: if the dir already exists
# but isn't owned by us, dockerd created it under `restart: unless-stopped`
# *before* start.sh ran (host boot, `systemctl restart docker`, or any
# event that bounces dockerd). The `chmod 700` below would fail with a
# cryptic "Operation not permitted"; surface a clear sudo recipe instead.
if [[ -d "$COOKIES_HOST_PATH" && ! -O "$COOKIES_HOST_PATH" ]]; then
    owner=$(stat -c '%U:%G' "$COOKIES_HOST_PATH" 2>/dev/null || echo "unknown")
    echo "✗ $COOKIES_HOST_PATH is owned by $owner, not $(whoami)." >&2
    echo "  dockerd likely auto-created this under restart: unless-stopped" >&2
    echo "  before start.sh ran. Restore ownership and re-run:" >&2
    echo "    sudo chown -R $(whoami):$(id -gn) \"$COOKIES_HOST_PATH\"" >&2
    echo "    sudo chmod 700 \"$COOKIES_HOST_PATH\"" >&2
    exit 1
fi
mkdir -p "$COOKIES_HOST_PATH"
chmod 700 "$COOKIES_HOST_PATH"
if ! sops --decrypt --input-type binary --output-type binary env/cookies.sops > "$COOKIES_HOST_PATH/.cookies"; then
    echo "✗ sops decrypt of cookies failed — aborting." >&2
    rm -f "$COOKIES_HOST_PATH/.cookies"
    exit 1
fi
chmod 600 "$COOKIES_HOST_PATH/.cookies"
export COOKIES_HOST_PATH
echo "✓ cookies decrypted ($COOKIES_HOST_PATH/.cookies)"

# ── vLLM overlay ──────────────────────────────────────────────────────────────
if [[ "${1:-}" == "vllm" ]]; then
    shift
    COMPOSE_FILES="$COMPOSE_FILES -f compose-vllm.yml"
    echo "✓ vLLM mode enabled (model=${VLLM_MODEL}, ctx=${VLLM_MODEL_MAX_CONTEXT_SIZE})"
fi

# ── Command dispatch ──────────────────────────────────────────────────────────
COMMAND="${1:-up}"

case "$COMMAND" in
  up)
    echo "Starting services..."
    docker compose $COMPOSE_FILES up -d
    ;;
  restart)
    echo "Restarting services..."
    docker compose $COMPOSE_FILES down
    docker compose $COMPOSE_FILES up -d
    ;;
  build)
    echo "Rebuilding and starting services..."
    docker compose $COMPOSE_FILES build
    docker compose $COMPOSE_FILES up -d
    ;;
  down)
    echo "Stopping services..."
    docker compose $COMPOSE_FILES down
    rm -rf "$COOKIES_HOST_PATH"
    ;;
  *)
    echo "Usage: $0 [vllm] [up|restart|build|down]"
    exit 1
    ;;
esac

echo "Done."
