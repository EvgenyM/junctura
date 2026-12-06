#!/usr/bin/env bash
# Encrypt a yt-dlp cookies file into env/cookies.sops, ensuring the Netscape
# magic header is present (yt-dlp rejects files without it).
#
# Usage:
#   ./scripts/encrypt_cookies.sh <plaintext-cookies.txt>  # encrypt a fresh export
#   ./scripts/encrypt_cookies.sh --fix                    # inject header into existing sops file
#
# Plaintext never lands on disk — all transformations go through process
# substitution. After re-encrypting, the running stack's bind-mount target is
# refreshed in-place (inode preserved) and junctura-extractor is restarted
# so the change takes effect without a full stack down/up.
set -euo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
SOPS_FILE="$REPO_ROOT/env/cookies.sops"
# $COOKIES_HOST_PATH is the cookies *directory* (bind-mount source) post-fd1f00b;
# the actual cookies file lives at $RUNTIME_DIR/.cookies inside it.
RUNTIME_DIR="${COOKIES_HOST_PATH:-${XDG_RUNTIME_DIR:-/tmp}/junctura-cookies}"
RUNTIME_FILE="$RUNTIME_DIR/.cookies"
SOPS_YAML="$REPO_ROOT/.sops.yaml"
NETSCAPE_HEADER='# Netscape HTTP Cookie File'

# Pass stdin through; prepend the Netscape magic header if the file lacks it.
ensure_header() {
    awk -v hdr="$NETSCAPE_HEADER" '
        NR == 1 {
            if ($0 ~ /^# (Netscape )?HTTP Cookie File/) { print; next }
            print hdr
            print "# This is a generated file. Do not edit."
            print ""
        }
        { print }
    '
}

encrypt_to_sops() {
    # $1: process-substitution path — plaintext flows through an FD, not disk.
    # Creation rule in .sops.yaml (env/cookies\.sops$) supplies the PGP key.
    # We encrypt to a .new temp first so a failure never corrupts the live file.
    sops --encrypt \
         --input-type binary --output-type binary \
         --filename-override "$SOPS_FILE" \
         "$1" > "$SOPS_FILE.new"
    mv "$SOPS_FILE.new" "$SOPS_FILE"
}

case "${1:-}" in
    --fix)
        echo "→ Injecting Netscape header into existing env/cookies.sops..."
        encrypt_to_sops <(
            sops --decrypt --input-type binary --output-type binary "$SOPS_FILE" \
                | ensure_header
        )
        ;;
    -h|--help|"")
        cat <<EOF
Usage: $0 <plaintext-cookies-file>
       $0 --fix

  <file>  Encrypt a fresh plaintext cookies export to env/cookies.sops.
          Netscape magic header is injected automatically if absent.
  --fix   Decrypt existing env/cookies.sops, ensure header is present,
          re-encrypt. Use once to repair a header-less sops file.

Plaintext never touches disk. After encrypting, the running extractor
container is refreshed automatically if it is up. Commit env/cookies.sops
after running.
EOF
        exit 0
        ;;
    *)
        [[ -f "$1" ]] || { echo "✗ Not a file: $1" >&2; exit 1; }
        echo "→ Encrypting $1 → env/cookies.sops..."
        encrypt_to_sops <(ensure_header < "$1")
        ;;
esac

# Round-trip verify — decrypt and confirm header is present.
# head -1 closes the pipe early; || true prevents SIGPIPE from aborting.
echo "→ Verifying header in re-encrypted file..."
FIRST_LINE=$(sops --decrypt --input-type binary --output-type binary "$SOPS_FILE" | head -1) || true
if [[ "$FIRST_LINE" != *"HTTP Cookie File"* ]]; then
    echo "✗ Header missing after encrypt. First line: $FIRST_LINE" >&2
    exit 2
fi
echo "✓ Header OK: $FIRST_LINE"

# Refresh the running bind-mount target in-place (> preserves inode, so the
# container sees the new content without a mount cycle).
if docker ps --format '{{.Names}}' | grep -qx 'junctura-extractor'; then
    echo "→ Refreshing $RUNTIME_FILE in-place..."
    sops --decrypt --input-type binary --output-type binary "$SOPS_FILE" \
        > "$RUNTIME_FILE"
    chmod 600 "$RUNTIME_FILE"
    echo "→ Restarting junctura-extractor..."
    docker restart junctura-extractor >/dev/null
    echo "✓ Extractor restarted with refreshed cookies."
else
    echo "ℹ Extractor not running — skipping live refresh."
    echo "  $RUNTIME_FILE will be updated on the next ./start.sh run."
fi

echo ""
echo "✓ Done. Commit env/cookies.sops to persist the change."
