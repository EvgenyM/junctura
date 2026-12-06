#!/usr/bin/env bash
# Render the data-model ERD from Django models and splice it into
# docs/architecture/data-model.md.
#
#   scripts/render_erd.sh           # update the doc (default)
#   scripts/render_erd.sh --check   # exit 1 if the doc is stale (CI)
#
# The Django side runs via `docker exec junctura-web` (fast, assumes the
# stack is up). Splicing happens on the host, so we never need to write
# back into the container.
set -euo pipefail

cd "$(dirname "$0")/.."

DOC="docs/architecture/data-model.md"
MODE="${1:---write}"

block=$(docker exec junctura-web python manage.py render_erd)

BLOCK="$block" DOC_PATH="$DOC" MODE="$MODE" python3 <<'PY'
import os, sys, pathlib

doc_path = pathlib.Path(os.environ["DOC_PATH"])
mode = os.environ["MODE"]
block = os.environ["BLOCK"]

START, END = "<!-- ERD_AUTOGEN_START -->", "<!-- ERD_AUTOGEN_END -->"
current = doc_path.read_text()
if START not in current or END not in current:
    sys.exit(f"ERROR: markers {START!r}/{END!r} missing from {doc_path}")

before, rest = current.split(START, 1)
_, after = rest.split(END, 1)
updated = f"{before}{START}\n{block}\n{END}{after}"

if mode == "--check":
    if current != updated:
        sys.exit(
            f"ERD is stale. Run scripts/render_erd.sh (without --check) and "
            f"commit the result.\nTarget file: {doc_path}"
        )
    print("ERD is up to date.")
elif mode == "--write":
    if current == updated:
        print("ERD already up to date; no changes.")
    else:
        doc_path.write_text(updated)
        print(f"Updated {doc_path}")
else:
    sys.exit(f"Unknown mode {mode!r}; use --write or --check")
PY
