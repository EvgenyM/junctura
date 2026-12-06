#!/usr/bin/env bash
# Render the service-topology diagram from compose files into:
#   docs/architecture/services.svg   — pre-rendered with mermaid-cli +
#                                      ELK layout (GitHub doesn't bundle
#                                      ELK, so we ship the rendered SVG)
#   docs/architecture/services.md    — autogen block embeds services.svg
#                                      between the ARCH_AUTOGEN markers
#
#   scripts/render_arch.sh           # update both artifacts (default)
#   scripts/render_arch.sh --check   # exit 1 if either is stale (CI gate)
#
# Pure host-side. No stack-up requirement, no PyYAML, no Node — the
# Python renderer shells out to `docker compose config --format json`,
# and SVG rendering runs inside the official `minlag/mermaid-cli`
# Docker image (which bundles Mermaid + headless Chromium + ELK).
set -euo pipefail

cd "$(dirname "$0")/.."

DOC="docs/architecture/services.md"
SVG="docs/architecture/services.svg"
MERMAID_CLI_IMAGE="minlag/mermaid-cli:11.12.0"
MODE="${1:---write}"

# 1. Generate Mermaid source. render_arch.py emits ```mermaid …``` —
#    strip the fence for mermaid-cli's input.
block=$(python3 scripts/render_arch.py 2>/dev/null)
mmd_only=$(printf '%s\n' "$block" | sed '1d;$d')

# 2. Render Mermaid → SVG via docker. -u keeps the output owned by the
#    invoking user. Image is pinned for determinism (bump MERMAID_CLI_IMAGE
#    deliberately and re-render to update).
#
#    On a fresh machine the image isn't cached — surface a heads-up
#    rather than blocking silently for ~3 min on the first compose-
#    touching commit.
if ! docker image inspect "$MERMAID_CLI_IMAGE" >/dev/null 2>&1; then
    echo "render_arch: $MERMAID_CLI_IMAGE not cached locally — pulling (~500 MB, ~2-3 min)..." >&2
    docker pull "$MERMAID_CLI_IMAGE" >&2
fi

tmp_dir=$(mktemp -d)
trap 'rm -rf "$tmp_dir"' EXIT
printf '%s\n' "$mmd_only" >"$tmp_dir/services.mmd"
docker run --rm -u "$(id -u):$(id -g)" -v "$tmp_dir:/data" \
    "$MERMAID_CLI_IMAGE" \
    -i /data/services.mmd -o /data/services.svg >/dev/null

new_svg=$(cat "$tmp_dir/services.svg")

# 3. The autogen block in services.md just embeds the SVG. The dynamic
#    part is the SVG file itself; the embed text is constant.
read -r -d '' EMBED <<'EOF' || true
<p align="center">
  <img src="services.svg" alt="junctura service topology" />
</p>

> Run `python3 scripts/render_arch.py` to print the Mermaid source
> (e.g. for copying into <https://mermaid.live>). The SVG above is
> pre-rendered with the ELK layout engine, which GitHub's Mermaid
> bundle doesn't load — so we ship the rendered output.
EOF

EMBED="$EMBED" NEW_SVG="$new_svg" DOC_PATH="$DOC" SVG_PATH="$SVG" MODE="$MODE" python3 <<'PY'
import os, sys, pathlib

doc_path = pathlib.Path(os.environ["DOC_PATH"])
svg_path = pathlib.Path(os.environ["SVG_PATH"])
mode = os.environ["MODE"]
embed = os.environ["EMBED"]
new_svg = os.environ["NEW_SVG"]

START, END = "<!-- ARCH_AUTOGEN_START -->", "<!-- ARCH_AUTOGEN_END -->"
current_doc = doc_path.read_text()
if START not in current_doc or END not in current_doc:
    sys.exit(f"ERROR: markers {START!r}/{END!r} missing from {doc_path}")

before, rest = current_doc.split(START, 1)
_, after = rest.split(END, 1)
updated_doc = f"{before}{START}\n{embed}\n{END}{after}"

current_svg = svg_path.read_text() if svg_path.exists() else ""

doc_drift = current_doc != updated_doc
svg_drift = current_svg != new_svg

if mode == "--check":
    issues = []
    if doc_drift:
        issues.append(f"{doc_path} (markdown embed)")
    if svg_drift:
        issues.append(f"{svg_path} (rendered SVG)")
    if issues:
        sys.exit(
            "Service topology is stale:\n  "
            + "\n  ".join(issues)
            + "\nRun scripts/render_arch.sh (without --check) and commit the result."
        )
    print("Service topology is up to date.")
elif mode == "--write":
    if not doc_drift and not svg_drift:
        print("Service topology already up to date; no changes.")
    else:
        if doc_drift:
            doc_path.write_text(updated_doc)
            print(f"Updated {doc_path}")
        if svg_drift:
            svg_path.write_text(new_svg)
            print(f"Updated {svg_path}")
else:
    sys.exit(f"Unknown mode {mode!r}; use --write or --check")
PY
