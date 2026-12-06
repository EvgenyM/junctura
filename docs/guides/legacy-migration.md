# Migrating legacy filesystem data

If you have existing data under `DATA_ROOT_PATH` (sources, audio, transcriptions, summaries) from
a pre-PR-3 deployment, import it into PostgreSQL + MinIO with the `migrate_filesystem` management
command. Idempotent — safe to re-run.

Prerequisites: stack running in vLLM mode (`./start.sh vllm`) so `junctura-web`, `postgres`, and
`minio` are healthy.

```bash
# Load secrets (same pattern as start.sh)
set -a
source env/config.env
source <(sops --decrypt --input-type dotenv --output-type dotenv env/secrets.env.sops)
set +a

# Dry run — reports which content_ids will be imported, makes no changes
docker compose -f compose-dev.yml -f compose-vllm.yml run --rm --no-deps \
  --entrypoint python \
  -v ${DATA_ROOT_PATH}:/data:ro \
  junctura-web manage.py migrate_filesystem --data-root /data --dry-run

# Real run — uploads blobs to MinIO and creates DB rows
docker compose -f compose-dev.yml -f compose-vllm.yml run --rm --no-deps \
  --entrypoint python \
  -v ${DATA_ROOT_PATH}:/data:ro \
  junctura-web manage.py migrate_filesystem --data-root /data
```

What it imports:
- `sources/` → MinIO bucket `junctura-sources` + `Blob(source_video)` rows
- `audio/` → MinIO bucket `junctura-audio` + `Blob(extracted_audio)` rows
- `text/*.json` → `Transcription` rows
- `summaries/*.html` → `Summary` rows (raw/cleaned pairs auto-detected)

Flags:
- `--dry-run` — no writes
- `--skip-minio` — create DB rows only, skip blob upload

Summary files that don't match the `{content_id}_{model}_ctx{N}_{strategy}.html` naming pattern
are skipped (e.g. ad-hoc benchmark exports); import those manually via the admin if needed.
