#!/usr/bin/env bash
# local.sh — CPU-only junctura stack for dev boxes without an NVIDIA GPU.
#
# Usage:
#   ./scripts/local.sh [up|build|down|ps|logs [service...]]
#
# Runs the summarize path (see compose-local.yml) against an OpenAI-compatible
# LLM server on the host. Unlike start.sh it needs no GPG key or SOPS: all
# credentials are throwaway values generated into env/local.env (gitignored)
# on first run. Smoke it with: python3 scripts/local_smoke_summarize.py
#
# Works with macOS's stock bash 3.2.
set -euo pipefail
cd "$(dirname "$0")/.."

LOCAL_ENV=env/local.env
TEMPLATE=env/local.env.example
SERVICES=(media-processing-broker postgres pgbouncer junctura-web media-summarizer)
COMPOSE=(docker compose -f compose-dev.yml -f compose-local.yml)

# ── First run: materialise env/local.env with generated credentials ─────────
if [[ ! -f "$LOCAL_ENV" ]]; then
    (
        umask 077
        while IFS= read -r line || [[ -n "$line" ]]; do
            if [[ "$line" == *=generate ]]; then
                echo "${line%=generate}=$(openssl rand -hex 32)"
            else
                echo "$line"
            fi
        done < "$TEMPLATE" > "$LOCAL_ENV"
    )
    echo "✓ created $LOCAL_ENV (generated credentials)"
fi

set -a
source env/config.env
source "$LOCAL_ENV"
set +a

# compose-dev.yml interpolates these for services the local stack doesn't
# start (extractor cookies mount, ollama user) — give them harmless values so
# compose can parse the file.
export COOKIES_HOST_PATH="${TMPDIR:-/tmp}/junctura-local-cookies"
mkdir -p "$COOKIES_HOST_PATH"
DOCKER_UID="$(id -u)"
DOCKER_GID="$(id -g)"
export DOCKER_UID DOCKER_GID

require_llm_key() {
    if [[ -z "${LOCAL_LLM_API_KEY:-}" || "${LOCAL_LLM_API_KEY}" == "set-me" ]]; then
        echo "✗ Set LOCAL_LLM_API_KEY in $LOCAL_ENV — your host LLM server's own" >&2
        echo "  API key (e.g. from oMLX's settings), or 'empty' if it runs without" >&2
        echo "  auth — then re-run." >&2
        exit 1
    fi
}

COMMAND="${1:-up}"
case "$COMMAND" in
  up)
    require_llm_key
    "${COMPOSE[@]}" up -d "${SERVICES[@]}"
    ;;
  build)
    require_llm_key
    "${COMPOSE[@]}" build junctura-web media-summarizer
    "${COMPOSE[@]}" up -d "${SERVICES[@]}"
    ;;
  down)
    "${COMPOSE[@]}" down
    ;;
  ps)
    "${COMPOSE[@]}" ps
    ;;
  logs)
    shift
    "${COMPOSE[@]}" logs -f --tail 100 "$@"
    ;;
  *)
    echo "Usage: $0 [up|build|down|ps|logs [service...]]" >&2
    exit 1
    ;;
esac
