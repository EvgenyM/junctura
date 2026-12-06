"""
Model cache helper — bridges worker on-disk caches with the MinIO durability
layer described in `docs/minio-model-registry.md`.

Three subcommands, all driven by the same (service-prefix, local-dir) pair:

    pull   <service> <local_dir>   download missing/changed objects → local_dir
    push   <service> <local_dir>   upload missing/changed local files → MinIO
    status <service> <local_dir>   diff (counts + sizes), no transfer

Best-effort design: every command always exits 0. Failures (MinIO down, bucket
missing, partial transfers) are logged and swallowed so they never block the
worker entrypoint or a successful job's ack.

Bucket: $MINIO_BUCKET_MODELS (default junctura-models). Service prefix is a
free-form path segment — workers use `transcriber/huggingface`,
`summarizer/huggingface`, `summarizer/tiktoken`.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Iterator

from queues.minio_client import MinioClient


BUCKET = os.environ.get("MINIO_BUCKET_MODELS", "junctura-models")


def _log(msg: str) -> None:
    print(f"[model_cache] {msg}", flush=True)


def _client() -> MinioClient | None:
    try:
        c = MinioClient()
        c.ensure_bucket(BUCKET)
        return c
    except Exception as e:
        _log(f"WARN: MinIO unavailable ({e}); skipping")
        return None


def _normalize_prefix(service: str) -> str:
    """No leading slash; trailing slash so list_objects scopes cleanly."""
    return service.strip("/") + "/"


_PUSH_SKIP_PARTS = {"logs", "tmp"}


def _should_push(rel_parts: tuple[str, ...]) -> bool:
    """Filter HF telemetry / scratch dirs that aren't model weights. The
    biggest offender is `xet/logs/*.log` (HF Hub xet protocol writes
    multi-MB session logs there)."""
    return not (set(rel_parts) & _PUSH_SKIP_PARTS)


def _iter_local_files(local_dir: Path) -> Iterator[tuple[Path, int]]:
    """Walk `local_dir`, yield (path, size). Skips symlinks and unreadable
    files defensively — HF caches are real files in practice."""
    for p in local_dir.rglob("*"):
        if p.is_symlink() or not p.is_file():
            continue
        try:
            yield p, p.stat().st_size
        except OSError:
            continue


def cmd_pull(service: str, local_dir: str) -> None:
    """Restore objects from `<bucket>/<service>/` into `local_dir`. Skips
    objects whose local file already matches in size."""
    prefix = _normalize_prefix(service)
    target = Path(local_dir)
    target.mkdir(parents=True, exist_ok=True)

    c = _client()
    if c is None:
        return

    t0 = time.perf_counter()
    pulled = skipped = failures = 0
    bytes_pulled = 0

    for key, remote_size in c.list_objects(BUCKET, prefix):
        rel = key[len(prefix):]
        if not rel:
            continue
        local_path = target / rel
        if local_path.exists() and local_path.is_file():
            try:
                if local_path.stat().st_size == remote_size:
                    skipped += 1
                    continue
            except OSError:
                pass
        local_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            c.fget(BUCKET, key, str(local_path))
            pulled += 1
            bytes_pulled += remote_size
        except Exception as e:
            failures += 1
            # "failures" not "errors": Loki's auto-level detector tags any
            # line containing "error" as level=error, which would brand
            # successful no-op summaries (failures=0) as errors in Grafana.
            _log(f"WARN: pull failed for {key}: {e}")

    elapsed = time.perf_counter() - t0
    _log(
        f"pull {service} ← s3://{BUCKET}/{prefix}: "
        f"pulled={pulled} ({bytes_pulled / 1e6:.1f} MB), "
        f"skipped={skipped}, failures={failures}, {elapsed:.1f}s"
    )


def cmd_push(service: str, local_dir: str) -> None:
    """Upload files from `local_dir` into `<bucket>/<service>/`. Skips files
    whose remote object already matches in size (delta-only)."""
    prefix = _normalize_prefix(service)
    source = Path(local_dir)
    if not source.is_dir():
        _log(f"push {service}: source dir {source} missing; nothing to push")
        return

    c = _client()
    if c is None:
        return

    remote_sizes: dict[str, int] = {
        key[len(prefix):]: size
        for key, size in c.list_objects(BUCKET, prefix)
        if key.startswith(prefix)
    }

    t0 = time.perf_counter()
    pushed = skipped = failures = 0
    bytes_pushed = 0

    for path, local_size in _iter_local_files(source):
        rel_path = path.relative_to(source)
        if not _should_push(rel_path.parts):
            skipped += 1
            continue
        rel = str(rel_path)
        if remote_sizes.get(rel) == local_size:
            skipped += 1
            continue
        key = prefix + rel
        try:
            c.fput(BUCKET, key, str(path))
            pushed += 1
            bytes_pushed += local_size
        except Exception as e:
            failures += 1
            _log(f"WARN: push failed for {rel}: {e}")

    elapsed = time.perf_counter() - t0
    _log(
        f"push {service} → s3://{BUCKET}/{prefix}: "
        f"pushed={pushed} ({bytes_pushed / 1e6:.1f} MB), "
        f"skipped={skipped}, failures={failures}, {elapsed:.1f}s"
    )


def cmd_status(service: str, local_dir: str) -> None:
    """Print local vs remote diff. No transfer."""
    prefix = _normalize_prefix(service)
    source = Path(local_dir)

    c = _client()
    if c is None:
        return

    remote: dict[str, int] = {
        key[len(prefix):]: size
        for key, size in c.list_objects(BUCKET, prefix)
        if key.startswith(prefix)
    }
    local: dict[str, int] = {}
    if source.is_dir():
        for path, size in _iter_local_files(source):
            local[str(path.relative_to(source))] = size

    only_remote = set(remote) - set(local)
    only_local = set(local) - set(remote)
    size_mismatch = {k for k in (set(remote) & set(local)) if remote[k] != local[k]}

    _log(
        f"status {service} (s3://{BUCKET}/{prefix} ↔ {source}): "
        f"remote={len(remote)} ({sum(remote.values()) / 1e6:.1f} MB), "
        f"local={len(local)} ({sum(local.values()) / 1e6:.1f} MB)"
    )
    _log(
        f"  only_remote={len(only_remote)}, only_local={len(only_local)}, "
        f"size_mismatch={len(size_mismatch)}"
    )


def main(argv: list[str]) -> int:
    if len(argv) != 4:
        print(
            "usage: python -m scripts.model_cache {pull|push|status} <service> <local_dir>",
            file=sys.stderr,
        )
        return 0
    cmd, service, local_dir = argv[1], argv[2], argv[3]
    handler = {"pull": cmd_pull, "push": cmd_push, "status": cmd_status}.get(cmd)
    if handler is None:
        print(f"unknown command: {cmd}", file=sys.stderr)
        return 0
    try:
        handler(service, local_dir)
    except Exception as e:
        _log(f"WARN: {cmd} {service} crashed ({e}); ignoring")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
