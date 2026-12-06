#!/usr/bin/env bash
set -euo pipefail

if [ -z "${1:-}" ]; then
    echo "Usage: $0 <media_url> [--force] [--force-stages extract,transcribe,...]"
    exit 1
fi

# Source config (API_BASE_URL, etc.)
set -a
source env/config.env
set +a

# Override API_BASE_URL to hit the published port from the host
export API_BASE_URL="http://localhost:8000"

source venv-client/bin/activate
python3 test/pipeline_runner.py "$@"
