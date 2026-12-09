# MinIO Model Registry — Plan (DRAFT)

Status: **draft, revision 2** — do not implement until approved.

## Goal
Make MinIO the durable source of truth for the worker model caches (HF Hub blobs + tiktoken BPE files). On a clean machine, first run downloads from upstream once and pushes to MinIO; every subsequent container, even on a torched volume, pulls from MinIO instead of the internet.

## Scope (this PR)
| Worker | Caches in scope |
|---|---|
| `junctura-transcriber` | `~/.cache/huggingface/{hub,xet}` — Whisper, alignment, pyannote diarization |
| `junctura-summarizer` | `~/.cache/huggingface` (currently unused but reserved), `~/.cache/tiktoken` |

**Out of scope (parked):**
- **Ollama models** — different container, different format (GGUF), different registry; deserves its own pass.
- **vLLM / HF Hub model weights served by vLLM** — those live where vLLM caches them; orthogonal.
- **Cookies blob** — already discussed as a separate refactor.

## Architecture

### MinIO layout
New bucket: `junctura-models` (versioning OFF — these are content-addressable enough via HF's own structure).

```
junctura-models/
├── transcriber/huggingface/...   (mirrors /root/.cache/huggingface tree)
└── summarizer/
    ├── huggingface/...
    └── tiktoken/...              (mirrors /root/.cache/tiktoken tree)
```

Per-service prefixes, no cross-service dedup. Trades a few hundred MB of duplication for a much simpler eviction story ("nuke `transcriber/` to force a re-pull").

### Cache-aside flow
```
worker container start
  └─ entrypoint: model_cache.py pull <service>
       ├─ MinIO has files → restore /root/.cache tree → fast start
       └─ MinIO empty → fall through, HF/tiktoken download on first use
  └─ exec worker
       └─ on each successful job completion:
            model_cache.py push <service>  (delta — skips files already in MinIO with matching size)
```

`pull` and `push` are direct file operations against the MinIO bucket. No HF lib monkey-patching, no library hooks. The trick is that HF and tiktoken treat their cache as authoritative — if the file is on disk in the right path, they don't go to the network. We just put it there before they look.

### Resilience layers

The promise of this PR is "zero internet downloads after the first one, ever — even if the host is nuked." That promise rests on three layers, each surviving a wider blast than the previous:

| Layer | Survives | Recovery source | Recovery cost |
|---|---|---|---|
| **L1 — Named volumes** (today) | Container recreate | Local Docker volume | 0 s — already on disk |
| **L2 — MinIO bucket** (this PR) | `docker volume rm`, container layer wipe | Local MinIO blobs | seconds (LAN copy) |
| **L3 — `junctura-backup` snapshot** (PR #12) | Full Docker purge, MinIO data wipe, host reinstall | age-encrypted snapshot (local + off-host replica) | minutes (decrypt + restore + mirror) |

L3 is what holds the promise together. The chain on a worst-case rebuild: restore the latest snapshot → `junctura-models` repopulates inside MinIO → next worker start triggers L2 pull → upstream is never contacted. Off-host replication via `scripts/backup.sh replicate` (rsync or S3, both already shipped) extends the same guarantee across host loss.

**Bucket discovery in the backup container is hardcoded.** `docker/backup/cli.sh:30-33` defines `BUCKETS=("${MINIO_BUCKET_SOURCES:-junctura-sources}" "${MINIO_BUCKET_AUDIO:-junctura-audio}")` — it does **not** auto-discover. Adding `junctura-models` requires extending that array (with a `MINIO_BUCKET_MODELS` env override for parity). Snapshots taken before this change won't carry the new bucket; that's harmless — the worst case is a one-time fall-through to upstream, which then repopulates MinIO normally.

### Storage layout — Option B (locked rev 2)

**Decision: keep the three named volumes as a performance cache; MinIO is the durability layer.** Same fast-start as today; recovery from `docker volume rm` falls through to MinIO instead of the internet.

Behavior at startup:
- Volume already populated → skip pull (today's fast path).
- Empty volume (post `docker volume rm`) → pull from MinIO (~5–10 s).
- Empty volume AND empty MinIO → upstream download (one time per machine, ever).

Trade accepted: two layers to reason about (volume + MinIO). The architectural-cleanliness alternative (drop volumes, pure MinIO) was considered and rejected because the per-restart 5–10 s tax and the writable-layer bloat (2 GB per worker into Docker root FS) outweighed the simpler mental model.

## Implementation

### Files to add
1. **`scripts/model_cache.py`** — single helper, three commands:
   - `pull <service> <local_dir>` — list `junctura-models/<service>/` from MinIO, download missing-or-changed files.
   - `push <service> <local_dir>` — walk `<local_dir>`, upload missing-or-changed files to MinIO under `<service>/`.
   - `status <service> <local_dir>` — diff (counts + sizes), no transfer. For diagnostics.
   - "Changed" = different size; we trust HF's own SHA-pinned naming for content integrity.

### Files to change
2. **`docker/Dockerfile-media-transcriber`, `docker/Dockerfile-media-summarizer`** — add a thin entrypoint shim that runs `model_cache.py pull <service>` before exec'ing the worker. (Or extend the existing entrypoint script if there is one — TBD on read.)
3. **`queues/queue_handler.py`** — add a single `_post_job_hook()` call at the end of `handle_message()` success path. Implementation runs `model_cache.py push` in a non-blocking subprocess. Keeps the model-cache concern out of `QueueHandler`'s core.
4. **`compose-dev.yml`** — add `junctura-models` to `minio-init` bucket creation.
5. **`requirements/transcriber.txt`, `requirements/summarizer.txt`** — `minio` package (already present in transcriber for audio streaming; verify summarizer).
6. **`docker/backup/cli.sh`** — extend `BUCKETS` array with `"${MINIO_BUCKET_MODELS:-junctura-models}"` so snapshot/restore covers the new bucket. No other backup-script changes needed (mirror, manifest, restore loops are already bucket-array-driven).

## Failure modes & resolutions

| Scenario | Behavior |
|---|---|
| MinIO down at container start | Log warning, skip pull, fall through to HF download. Pipeline keeps working. |
| MinIO bucket empty (first run ever) | Pull is a no-op; HF downloads on first model use — the transcriber only with `TRANSCRIBER_HF_HUB_OFFLINE=0`, since it runs offline by default; push at first-job-end populates MinIO. |
| Pull fails mid-transfer | Local cache half-populated; HF will re-download missing files. Idempotent. |
| Two workers push concurrently | MinIO last-write-wins on identical bytes (HF blobs are SHA-named) — safe. |
| Model spec change (new model ID) | Old blobs orphaned in MinIO; not auto-evicted. Manual `mc rm` if it matters. Document this. |

## Test plan

Each scenario maps to one of the resilience layers. Network egress is monitored during the runs that claim "no upstream download" (e.g. `tcpdump -i any 'host huggingface.co or host cdn-lfs.huggingface.co'` from the host, or simply confirming HF cache file mtimes don't update).

1. **L1 — Cold start.** Wipe local volumes + bucket. Run `/smoke short`. Expect upstream download + MinIO populated. Records the upstream-touch baseline.
2. **L1 — Warm start (default path).** Re-run `/smoke short` with everything in place. Expect skip-pull (volume already populated), no MinIO traffic, no upstream traffic.
3. **L2 — Volume-loss recovery.** `docker volume rm hf-cache-transcriber tiktoken-cache hf-cache-summarizer`. Run `/smoke short`. Expect MinIO pull (no internet hit), pipeline passes.
4. **L2 — MinIO-bucket-loss recovery.** `mc rm --recursive --force local/junctura-models/`. Run `/smoke short`. Expect upstream download (cache repopulated), then MinIO repopulated at job end.
5. **L2 — MinIO down.** Stop `junctura-minio`. Run `/smoke short`. Expect warning, fall through to HF; pipeline still passes (volumes still hold the cache).
6. **L3 — Full Docker purge → backup-restore recovery (upper bound).** This is the headline scenario.
   1. With caches warm and a fresh `./scripts/backup.sh snapshot` taken, tear everything down: `docker compose -f compose-dev.yml down -v`, then `docker system prune -a --volumes -f` and `docker volume prune -f`. MinIO data, named volumes, images — all gone.
   2. Bring the stack back up: `./start.sh` (rebuilds images, recreates volumes, MinIO comes up empty).
   3. Restore: `./scripts/backup.sh restore /backup/snapshots/junctura-<latest>.tar.zst.age`. MinIO repopulates from the snapshot, including `junctura-models`.
   4. Run `/smoke short` with egress monitored. **Expect zero traffic to huggingface.co.** Workers pull from MinIO at start; pipeline passes end-to-end.
   - This is the load-bearing test for the L3 promise. If this fails, the model-registry refactor has not delivered its core value.
7. **L3 — Backup contents check.** After step 6.1's snapshot, before the purge, inspect the snapshot manifest: confirm `junctura-models` is in `manifest.json`'s `buckets` field and the `minio/junctura-models/` directory in the tarball is non-empty.

## Out of this PR (followups)
- Ollama model mirroring — separate PR.
- Eviction / GC for orphaned blobs in MinIO — manual for now; revisit if it bites.
- Cross-service dedup via content-addressed root prefix — premature.

## Decisions (locked rev 2)
1. **Storage layout: Option B** — volumes as perf cache, MinIO as durability layer. (Section "Storage layout" above.)
2. **Push trigger: every successful job, delta-only.** Directory walk per job is ~50–200 ms; network transfer only on real deltas. Catches mid-pipeline tokenizer / model fetches that "first-job-only" would miss until next restart.
3. **No pre-merge bootstrap.** Day 1 of new code running goes through the cold-start path (empty MinIO → upstream download → push back). This deliberately exercises the population mechanism in real conditions instead of arriving with a pre-warmed bucket and never testing that branch. The test plan's step 1 ("L1 — Cold start") is therefore a live event, not an artificial setup.

## Revision history
- **rev 1 (2026-05-03)** — initial draft, three open decisions, backup/restore mentioned as a footnote.
- **rev 2 (2026-05-04)** — backup/restore promoted to a first-class L3 resilience layer with its own table row and a load-bearing full-Docker-purge test scenario. Corrected the bucket-discovery assumption: `docker/backup/cli.sh` has a hardcoded `BUCKETS` array, so a one-line script change is needed (added to "Files to change"). Three open decisions locked: Option B (volumes + MinIO), push every successful job (delta-only), no pre-merge bootstrap.
