---
description: Run the junctura L3 backup-restore validation — full Docker purge → snapshot-restore → smoke with HF egress monitoring. Proves the model registry's disaster-recovery layer.
argument-hint: (no arguments)
---

# /l3-validate — backup-restore validation for the MinIO model registry

Validates that the L3 layer of the model registry actually works: a worker container coming up cold can repopulate its model caches from the `junctura-backup` snapshot via MinIO, with **zero traffic to huggingface.co or its xet CDN** during the smoke run.

Working agreement: run before opening the PR for `feat/minio-model-registry`, and any time backup/restore code or `model_cache_targets` change. L1 (named volumes) and L2 (MinIO) are exercised by every smoke; L3 only fires on disaster recovery, so without an explicit destructive test it can rot silently.

The skill is partly autonomous and partly user-supervised: destructive ops (`down -v`, `system prune`) and the rebuild run from your shell; tcpdump + `sudo chmod` need to run in the user's terminal because sudo cache is per-tty.

## Preconditions

Halt with a clear error if any of these fail:

1. **Branch clean**: `git status` shows no uncommitted changes. The test takes 30+ min; stash or commit first.
2. **Real age keypair**: `BACKUP_AGE_RECIPIENT` in `env/config.env` must NOT match the regex `^age1placeholder0`. Same check for `BACKUP_AGE_IDENTITY` in `sops --decrypt --input-type dotenv --output-type dotenv env/secrets.env.sops` — must NOT start with `AGE-SECRET-KEY-1placeholder`. If placeholder, abort and tell the user to generate keys with `docker run --rm --entrypoint age-keygen junctura-backup:latest`, replace `BACKUP_AGE_RECIPIENT` in `env/config.env`, and replace `BACKUP_AGE_IDENTITY` in the sops file via `EDITOR=<replace-script> sops --input-type dotenv --output-type dotenv env/secrets.env.sops`. (See commit `559c526` for a worked example.)
3. **`.sops.yaml` regex matches the encrypted file**: grep for `env/secrets\.env\.sops$` in `.sops.yaml`. Older revisions had `env/secrets\.env$` which silently never matched; sops edits would fail with "no matching creation rules found".
4. **Stack is up + healthy**: `junctura-web` healthy, `junctura-postgres`/`junctura-minio`/`rabbitmq` Up, all three workers Up. If not, tell the user to `./start.sh` first — same gate as `/smoke`.
5. **Snapshot exists, OR caches are warm enough to take one**: `ls ~/junctura-backups/snapshots/` plus a check that MinIO `junctura-models` bucket has objects. Empty bucket means nothing useful to snapshot — abort with "run a /smoke first to warm caches".

## Procedure

### 0. Confirm with the user before going destructive

This test takes ~25–30 min wall-clock and prunes ALL Docker images on the host (not just junctura). Ask the user explicitly: "L3 test will purge every Docker image and rebuild from scratch (~20 min). Proceed?" Only continue on a clear yes.

### 1. Take a fresh snapshot if needed

If the latest snapshot in `~/junctura-backups/snapshots/` is older than the most recent successful pipeline run (compare against `processing_status=completed` rows in postgres or just ask the user), take a fresh one:

```bash
COOKIES_HOST_PATH="${XDG_RUNTIME_DIR:-/tmp}/junctura-cookies" ./scripts/backup.sh sync
COOKIES_HOST_PATH="${XDG_RUNTIME_DIR:-/tmp}/junctura-cookies" ./scripts/backup.sh snapshot
```

The `COOKIES_HOST_PATH` export is required because `compose-dev.yml` interpolates it on every compose invocation, and `./scripts/backup.sh` runs `docker compose run` against that file. The cookies file just needs to exist at the path; a prior `./start.sh up` populates it.

Capture the snapshot filename for step 6.

### 2. User starts tcpdump in a separate terminal

Cannot start tcpdump from Claude's Bash tool — sudo is per-tty, and the Bash tool's subshell isn't the user's interactive tty. Tell the user to run, in another terminal:

```bash
sudo tcpdump -i any -w /tmp/junctura-l3-egress.pcap \
  'host huggingface.co or host cas-bridge.xethub.hf.co'
```

**Don't include `host cdn-lfs.huggingface.co` or `host xet.huggingface.co`** — those names don't resolve from this host (HF migrated to xet). tcpdump fails at filter compile if any host doesn't resolve. The two that DO resolve cover both the API surface and the xet content CDN where actual model blobs come from.

Wait for the user to confirm tcpdump is running before step 3.

### 3. Tear down stack + drop named volumes

```bash
./start.sh down
COOKIES_HOST_PATH="${XDG_RUNTIME_DIR:-/tmp}/junctura-cookies" \
  docker compose -f compose-dev.yml down -v --remove-orphans
```

`./start.sh down` alone keeps named volumes — it's a `compose down` without `-v`. The second command is what actually drops `hf-cache-transcriber`, `torch-cache-transcriber` (when present), `hf-cache-summarizer`, `tiktoken-cache`, `minio-data`, `postgres-data`. Without volume drop the test is meaningless.

### 4. Prune images + build cache

```bash
docker system prune -a --volumes -f
docker volume prune -f
```

Reclaims ~38 GB on a typical junctura machine. Forces a real cold rebuild: image layers gone, pip cache mount gone.

### 5. Cold rebuild

```bash
./start.sh build
```

15–20 min. Run with `Bash run_in_background=true` and arm a `Monitor` over the output file with a tight grep filter for image-naming milestones + error patterns:

```
grep -E --line-buffered '(naming to docker.io|Pulled|exporting layers|writing image|^Done\.|error during|ERROR\]|failed to|Traceback|Killed)'
```

Wait for the build's bg task completion notification, then for an `until`-loop confirming workers Up + web healthy.

### 6. Restore from snapshot

```bash
COOKIES_HOST_PATH="${XDG_RUNTIME_DIR:-/tmp}/junctura-cookies" \
  ./scripts/backup.sh restore /backup/snapshots/<snapshot-filename>
```

Decrypts → tar-extracts → `pg_restore --clean --if-exists` → `mc mirror --remove` for each bucket. Postgres restore works against the running container because of `--clean --if-exists`.

### 7. Restart workers (CRITICAL — easy to forget)

```bash
docker restart junctura-extractor junctura-transcriber junctura-summarizer
```

`model_cache pull` runs once at container start (chained into the Dockerfile CMD). Workers that started in step 5 ran their pull against an empty MinIO and got nothing. Restarting now triggers a fresh pull from the now-populated MinIO. Without this restart, the smoke would fall back to downloading models from huggingface.co — falsifying the test.

After restart, verify the pull from worker logs:

```bash
docker logs junctura-transcriber 2>&1 | grep '\[model_cache\] pull' | tail -3
docker logs junctura-summarizer 2>&1 | grep '\[model_cache\] pull' | tail -3
```

Expect non-zero `pulled=N (XX MB)` numbers — that's the smoking gun that L2→L1 worked.

### 8. Smoke

Invoke the `/smoke` skill with `short` argument. The smoke must complete with a non-empty summary AND the workers must NOT hit huggingface.co during the run.

### 9. User Ctrl-C's tcpdump, runs chmod

After `/smoke` returns terminal status, ask the user to Ctrl-C tcpdump in their terminal, then have them run (via the `!` prefix at Claude prompt):

```
! sudo chmod 644 /tmp/junctura-l3-egress.pcap
```

### 10. Analyze the pcap

```bash
tcpdump -r /tmp/junctura-l3-egress.pcap -nn 2>/dev/null | wc -l
```

Determine the smoke window from worker timestamps (look for `Received a task, routing_key:` in transcriber logs for start, and the corresponding `Completed task` in summarizer for end). Count packets inside that window:

```bash
# Replace HH:MM lower/upper with the actual smoke window
tcpdump -r /tmp/junctura-l3-egress.pcap -nn 2>/dev/null \
  | awk '$1 >= "HH:MM_lower" && $1 < "HH:MM_upper"' | wc -l
```

Look at the worker logs for any `Downloading:` lines or `Loading <model>:` lines that imply HF/torch.hub fetches:

```bash
docker logs junctura-transcriber 2>&1 | grep -iE 'download|huggingface|pyannote|cas-bridge'
```

### 11. Verdict

PASS requires:
- `/smoke` passed (terminal `completed`, summary >100 chars).
- Smoke-window packet count to HF/xet hosts is **0**, OR all packets are TCP FIN/RST cleanup from connections that started before tcpdump (look at flags + timestamps; FIN-only sequences right at smoke start are pre-test cleanup).
- Worker logs show `[model_cache] pull ... pulled=N (positive_number MB)` from MinIO and NO `Downloading:` lines for new models during the smoke.

FAIL means we found a coverage gap: a model cache path that's not in `model_cache_targets`, or a model loader that downloads outside the registered cache directories. Print the worker `Downloading:` lines and the unexpected destination paths so the user can extend `model_cache_targets`.

Print:

```
L3-VALIDATE: PASS|FAIL
  branch:        <branch>
  snapshot:      <filename> (<size>)
  smoke window:  HH:MM:SS – HH:MM:SS (<duration>)
  smoke result:  PASS|FAIL <summary chars> chars
  HF packets:    <count> (filter: huggingface.co + cas-bridge.xethub.hf.co)
  L2 pull:       transcriber=<N MB>, summarizer=<N MB>
  Coverage gap:  <none | list of paths>
```

## Notes

- **Snapshot file is root-owned.** `./scripts/backup.sh snapshot` writes via the in-container backup process; resulting `*.tar.zst.age` is owned by root on the host. Restore handles that fine; manual `rm` would need sudo.
- **14 GB working dir is mostly sources, not models.** Most of `~/junctura-backups/working/` is `junctura-sources/` (raw videos). Models only ~1.5 GB. If disk pressure matters, the working dir can be deleted between runs — restore reads from the encrypted snapshot file directly.
- **Loki control-character JSON parse breakage** — `query_range` returns valid JSON whose log values contain raw `\x01`/`\x1b` bytes. Use `json.loads(s, strict=False)`. The `/smoke` skill's polling has the same gotcha.
- **Don't try to automate sudo from Claude.** Caching `sudo -v` in the user's tty doesn't help; the Bash tool's subshell has a different tty. Either run sudo commands in the user's terminal (recommended) or via the `!` prefix at the Claude prompt for one-shots.
- **Skill changes need a CC restart.** Edits to this file aren't live until Claude Code restarts (per `feedback_claude_slash_command_discovery.md`). `/clear` is not enough.
