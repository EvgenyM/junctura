#!/usr/bin/env bash
# backup CLI — runs inside the junctura-backup container.
#
# Layout:
#   /backup/working/              mutable, fast incremental sync target
#     postgres/junctura.dump      always full (pg_dump can't do incremental)
#     minio/<bucket>/             mc mirror — only changed objects copied
#     manifest.json               {generated_at, pg_version, sizes, buckets}
#   /backup/snapshots/            immutable encrypted point-in-time archives
#     junctura-<UTC>.tar.zst.age
#
# Subcommands separate concerns so terabyte-scale stacks can sync often
# (cheap, incremental) and snapshot less often (full encrypted archive).

set -euo pipefail

WORKDIR="${BACKUP_WORKDIR:-/backup/working}"
SNAPSHOT_DIR="${BACKUP_SNAPSHOT_DIR:-/backup/snapshots}"
RETAIN="${BACKUP_RETAIN:-7}"

PG_HOST="${POSTGRES_HOST:-postgres}"
PG_PORT="${POSTGRES_PORT:-5432}"
PG_USER="${POSTGRES_USER:-}"
PG_PASSWORD="${POSTGRES_PASSWORD:-}"
PG_DB="${POSTGRES_DB:-junctura}"

# GlitchTip uses a separate Postgres instance on the same network. Backed
# up alongside junctura-postgres so a /l3-validate full purge restores the
# error-tracking history along with the rest of the stack. Skipped silently
# when GLITCHTIP_DB_PASSWORD is unset (e.g. monitoring overlay disabled).
GT_PG_HOST="${GLITCHTIP_PG_HOST:-glitchtip-db}"
GT_PG_PORT="${GLITCHTIP_PG_PORT:-5432}"
GT_PG_USER="${GLITCHTIP_PG_USER:-glitchtip}"
GT_PG_DB="${GLITCHTIP_PG_DB:-glitchtip}"
GT_PG_PASSWORD="${GLITCHTIP_DB_PASSWORD:-}"

MINIO_ENDPOINT="${MINIO_ENDPOINT:-http://minio:9000}"
MINIO_USER="${MINIO_ROOT_USER:-}"
MINIO_PASS="${MINIO_ROOT_PASSWORD:-}"
BUCKETS=(
    "${MINIO_BUCKET_SOURCES:-junctura-sources}"
    "${MINIO_BUCKET_AUDIO:-junctura-audio}"
    "${MINIO_BUCKET_MODELS:-junctura-models}"
)

require_env() {
    local missing=()
    for var in "$@"; do
        [[ -z "${!var:-}" ]] && missing+=("$var")
    done
    if (( ${#missing[@]} > 0 )); then
        echo "✗ missing required env: ${missing[*]}" >&2
        exit 1
    fi
}

AGE_RECIPIENT="${BACKUP_AGE_RECIPIENT:-}"
AGE_IDENTITY="${BACKUP_AGE_IDENTITY:-}"

usage() {
    cat <<EOF
backup — junctura backup/restore tool

Subcommands:
  sync                    Update working/ from live stack (incremental)
  snapshot                Package working/ as encrypted tar.zst.age, prune
  restore <snapshot>      Decrypt and restore into live stack (state-replacing)
  replicate rsync <dst>   rsync working/ → destination (incremental)
  replicate s3 <s3-uri>   aws s3 sync working/ → S3 (incremental)
  ls                      List snapshots with sizes
  help                    Show this message

Working dir: $WORKDIR
Snapshots:   $SNAPSHOT_DIR
Retention:   keep newest $RETAIN snapshots (0 = unlimited)
EOF
}

mc_setup() {
    mc alias set --quiet local "$MINIO_ENDPOINT" "$MINIO_USER" "$MINIO_PASS" >/dev/null
}

write_manifest() {
    local pg_size gt_pg_size minio_size
    pg_size=$(stat -c '%s' "$WORKDIR/postgres/junctura.dump" 2>/dev/null || echo 0)
    gt_pg_size=$(stat -c '%s' "$WORKDIR/postgres/glitchtip.dump" 2>/dev/null || echo 0)
    minio_size=$(du -sb "$WORKDIR/minio" 2>/dev/null | awk '{print $1}')
    jq -n \
        --arg ts "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
        --arg pg_version "$(pg_dump --version | head -n1)" \
        --argjson pg_size "$pg_size" \
        --argjson gt_pg_size "$gt_pg_size" \
        --argjson minio_size "${minio_size:-0}" \
        --argjson buckets "$(printf '%s\n' "${BUCKETS[@]}" | jq -R . | jq -s .)" \
        '{generated_at: $ts, pg_version: $pg_version, pg_dump_size_bytes: $pg_size, glitchtip_pg_dump_size_bytes: $gt_pg_size, minio_size_bytes: $minio_size, buckets: $buckets}' \
        > "$WORKDIR/manifest.json"
}

cmd_sync() {
    require_env POSTGRES_USER POSTGRES_PASSWORD MINIO_ROOT_USER MINIO_ROOT_PASSWORD
    local pgdir="$WORKDIR/postgres"
    local miniodir="$WORKDIR/minio"
    mkdir -p "$pgdir" "$miniodir"

    echo "→ pg_dump $PG_DB"
    PGPASSWORD="$PG_PASSWORD" pg_dump \
        -h "$PG_HOST" -p "$PG_PORT" -U "$PG_USER" \
        -Fc --no-owner --no-acl \
        "$PG_DB" > "$pgdir/junctura.dump.tmp"
    mv "$pgdir/junctura.dump.tmp" "$pgdir/junctura.dump"

    if [[ -n "$GT_PG_PASSWORD" ]]; then
        echo "→ pg_dump $GT_PG_DB (glitchtip)"
        PGPASSWORD="$GT_PG_PASSWORD" pg_dump \
            -h "$GT_PG_HOST" -p "$GT_PG_PORT" -U "$GT_PG_USER" \
            -Fc --no-owner --no-acl \
            "$GT_PG_DB" > "$pgdir/glitchtip.dump.tmp"
        mv "$pgdir/glitchtip.dump.tmp" "$pgdir/glitchtip.dump"
    else
        echo "→ pg_dump glitchtip skipped (GLITCHTIP_DB_PASSWORD unset)"
        rm -f "$pgdir/glitchtip.dump"
    fi

    mc_setup
    for bucket in "${BUCKETS[@]}"; do
        echo "→ mc mirror local/$bucket → working/minio/$bucket"
        # --remove keeps working/ in lock-step with live state: objects
        # deleted from MinIO disappear from the mirror too. Without this,
        # the working dir would only ever grow.
        mc mirror --quiet --overwrite --remove "local/$bucket" "$miniodir/$bucket"
    done

    write_manifest
    echo "✓ sync complete"
}

cmd_snapshot() {
    require_env BACKUP_AGE_RECIPIENT
    [[ -d "$WORKDIR" && -f "$WORKDIR/postgres/junctura.dump" ]] \
        || { echo "✗ no working dir — run 'backup sync' first" >&2; exit 1; }

    mkdir -p "$SNAPSHOT_DIR"
    local ts out
    ts=$(date -u +%Y%m%dT%H%M%SZ)
    out="$SNAPSHOT_DIR/junctura-$ts.tar.zst.age"

    echo "→ snapshot → ${out##*/}"
    # Compress before encrypt: encrypted bytes are incompressible, so
    # tar | zstd | age yields the smallest artifact.
    tar -C "$WORKDIR" -cf - . \
        | zstd -T0 -q \
        | age -r "$AGE_RECIPIENT" -o "$out"
    echo "✓ snapshot $(du -h "$out" | awk '{print $1}')"

    if (( RETAIN > 0 )); then
        mapfile -t snapshots < <(ls -1 "$SNAPSHOT_DIR"/junctura-*.tar.zst.age 2>/dev/null | sort)
        local count=${#snapshots[@]}
        if (( count > RETAIN )); then
            local prune=$(( count - RETAIN ))
            for ((i=0; i<prune; i++)); do
                echo "→ prune ${snapshots[i]##*/}"
                rm -f "${snapshots[i]}"
            done
        fi
    fi
}

cmd_restore() {
    local snapshot="${1:-}"
    [[ -n "$snapshot" ]] || { echo "usage: backup restore <snapshot-file>" >&2; exit 1; }
    [[ -f "$snapshot" ]] || { echo "✗ not found: $snapshot" >&2; exit 1; }
    require_env BACKUP_AGE_IDENTITY POSTGRES_USER POSTGRES_PASSWORD MINIO_ROOT_USER MINIO_ROOT_PASSWORD

    echo "→ decrypt + extract → $WORKDIR (clearing existing)"
    rm -rf "$WORKDIR"
    mkdir -p "$WORKDIR"
    age -d -i <(printf '%s\n' "$AGE_IDENTITY") "$snapshot" \
        | zstd -d -q \
        | tar -C "$WORKDIR" -xf -

    echo "→ pg_restore $PG_DB (--clean --if-exists)"
    PGPASSWORD="$PG_PASSWORD" pg_restore \
        -h "$PG_HOST" -p "$PG_PORT" -U "$PG_USER" \
        --clean --if-exists --no-owner --no-acl \
        --dbname="$PG_DB" \
        "$WORKDIR/postgres/junctura.dump"

    if [[ -n "$GT_PG_PASSWORD" && -f "$WORKDIR/postgres/glitchtip.dump" ]]; then
        echo "→ pg_restore $GT_PG_DB (glitchtip, --clean --if-exists)"
        PGPASSWORD="$GT_PG_PASSWORD" pg_restore \
            -h "$GT_PG_HOST" -p "$GT_PG_PORT" -U "$GT_PG_USER" \
            --clean --if-exists --no-owner --no-acl \
            --dbname="$GT_PG_DB" \
            "$WORKDIR/postgres/glitchtip.dump"
    else
        echo "→ pg_restore glitchtip skipped (no dump or password)"
    fi

    mc_setup
    for bucket in "${BUCKETS[@]}"; do
        local src="$WORKDIR/minio/$bucket"
        if [[ -d "$src" ]]; then
            # --remove restores STATE: objects added to MinIO after the
            # snapshot was taken are deleted, matching the snapshot exactly.
            echo "→ mc mirror --remove → local/$bucket (state-replacing)"
            mc mirror --quiet --overwrite --remove "$src" "local/$bucket"
        else
            echo "⚠ no snapshot data for bucket $bucket — skipping"
        fi
    done

    echo "✓ restore complete"
}

cmd_replicate() {
    local kind="${1:-}"
    local dst="${2:-}"
    [[ -n "$kind" && -n "$dst" ]] \
        || { echo "usage: backup replicate <rsync|s3> <destination>" >&2; exit 1; }
    [[ -d "$WORKDIR" ]] \
        || { echo "✗ no working dir — run 'backup sync' first" >&2; exit 1; }

    case "$kind" in
        rsync)
            echo "→ rsync $WORKDIR/ → $dst"
            rsync -avz --delete --partial "$WORKDIR/" "$dst/"
            ;;
        s3)
            echo "→ aws s3 sync $WORKDIR/ → $dst"
            aws s3 sync --delete "$WORKDIR/" "$dst/"
            ;;
        *)
            echo "✗ unknown kind: $kind (expected rsync|s3)" >&2
            exit 1
            ;;
    esac
    echo "✓ replicate complete"
}

cmd_ls() {
    if ! ls "$SNAPSHOT_DIR"/junctura-*.tar.zst.age >/dev/null 2>&1; then
        echo "(no snapshots in $SNAPSHOT_DIR)"
        return
    fi
    ls -lh "$SNAPSHOT_DIR"/junctura-*.tar.zst.age | awk '{printf "%-10s  %s\n", $5, $NF}'
}

case "${1:-help}" in
    sync)      shift; cmd_sync "$@" ;;
    snapshot)  shift; cmd_snapshot "$@" ;;
    restore)   shift; cmd_restore "$@" ;;
    replicate) shift; cmd_replicate "$@" ;;
    ls)        shift; cmd_ls "$@" ;;
    help|-h|--help) usage ;;
    *)         echo "unknown command: $1" >&2; usage; exit 1 ;;
esac
