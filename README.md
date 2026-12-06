# Junctura

A tool to consolidate data streams and provide valuable insights.

## Pipeline

1. Obtain source with _yt-dlp_
2. Extract audio with _ffmpeg_
3. Transcribe and diarize with _WhisperX_ (faster-whisper + pyannote)
4. Summarize with an LLM (Ollama or vLLM backend)

Validated on RTX 4090:
- **vLLM (recommended):** `QuantTrio/Qwen3.5-9B-AWQ`, ctx=65536, `--gpu-memory-utilization 0.65`
- **Ollama:** `qwen3.5:9b` (Q4_K_M), ctx=16384
- See `gpu_profiles.yaml` for full benchmark data per GPU/model combination.

---

## Fresh setup

### 1. Prerequisites

**SOPS** (secrets encryption):
```bash
curl -LO https://github.com/getsops/sops/releases/download/v3.9.4/sops-v3.9.4.linux.amd64
sudo mv sops-v3.9.4.linux.amd64 /usr/local/bin/sops
sudo chmod +x /usr/local/bin/sops
```

**GPG key** (used by SOPS to encrypt/decrypt secrets):
```bash
# Generate a new key if you don't have one
gpg --full-generate-key   # choose RSA 4096, no expiry

# List your key fingerprint
gpg --list-secret-keys --keyid-format LONG
```

Put that fingerprint on every `pgp:` line of `.sops.yaml`, so `sops`
encrypts your secrets and cookies to your own key.

If joining an existing deployment, import the shared GPG key instead:
```bash
gpg --import shared-key.asc
```

### 2. Configuration

Open `env/config.env` and fill in the deployment-specific placeholders:

```bash
DATA_ROOT_PATH=~/your-data-directory   # where pipeline data is stored
OLLAMA_MODEL=qwen3.5:9b                # model you have pulled in Ollama
VLLM_MODEL=QuantTrio/Qwen3.5-9B-AWQ   # model for vLLM mode
```

All other values in `config.env` have sensible defaults and can be left as-is.

### 3. Secrets

Create `env/secrets.env` from the template and fill in real values:

```bash
cp env/samples.env env/secrets.env
# edit env/secrets.env with your actual credentials
```

Secrets required:

| Variable | Description |
|---|---|
| `HF_TOKEN` | HuggingFace token (for gated models) |
| `BROKER_USER` / `BROKER_PW` | RabbitMQ credentials |
| `GF_SECURITY_ADMIN_USER` / `GF_SECURITY_ADMIN_PASSWORD` | Grafana admin credentials |
| `GLITCHTIP_DB_PASSWORD` / `GLITCHTIP_SECRET_KEY` | GlitchTip error tracking |
| `GLITCHTIP_BOOTSTRAP_EMAIL` / `GLITCHTIP_BOOTSTRAP_PASSWORD` | Auto-bootstrap superuser (registered on first launch) |
| `SLACK_WEBHOOK_URL` | Slack alerts (set to `None` to disable) |
| `GLITCHTIP_DSN` | Optional override; leave empty for auto-bootstrap to populate via shared volume |
| `VLLM_API_KEY` | vLLM API key (set to `empty` if not using auth) |

Encrypt before committing:
```bash
sops --encrypt --input-type dotenv env/secrets.env > env/secrets.env.sops
git add env/secrets.env.sops
```

### 4. yt-dlp cookies

Required for age-restricted or login-gated sources:
```bash
# Place your cookies file at:
extractors/ytdl/cookies/.cookies
```

### 5. Start the stack

```bash
./start.sh build   # first run: build images and start
./start.sh         # subsequent runs
```

> [!NOTE]
> **First run may take a while** — workers download ~1.9 GB of models on the
> first transcribe job (WhisperX ~1.5 GB and pyannote ~80 MB from
> huggingface.co, wav2vec2 ~360 MB from `download.pytorch.org`). Once cached
> they're auto-seeded into MinIO's `junctura-models` bucket, so subsequent
> rebuilds pull from MinIO in seconds and snapshot/restore preserves the
> registry.
>
> **Known cold-cache caveat.** RabbitMQ's default 30-min consumer ack timeout
> will kill the transcriber's channel mid-job if the wav2vec2 cold download
> runs long on a slow link, surfacing as a `ChannelWrongStateError` crash.
> The bytes still land in the `hf-cache-transcriber` and
> `torch-cache-transcriber` named volumes — just re-run the same job and the
> second attempt completes in under a minute, seeding MinIO for everyone
> else.

---

## Running the pipeline

Once the stack is running, submit a URL:

```bash
./run_client.sh <url>
```

The pipeline picks it up automatically: extract → transcribe → summarize.

### Viewing a result

The summarizer emits a complete HTML document. Render the latest summary
for any `content_id` in a browser:

```
http://localhost:8000/content/<content_id>/summary/
```

The Django admin's `/admin/core/summary/.../change/` form is an *editor* —
it shows the HTML escaped inside a textarea. The route above just serves
the stored HTML with `Content-Type: text/html` so the browser renders it.

For JSON (multiple summaries per item, full metadata, transcripts, blobs),
the API is at `/api/content/<content_id>`.

### Re-running a pipeline stage

Force-redo is an API concern, not an env flag. POST to `/api/content` with
either:

- `"force": true` — re-run every stage for that `content_id`, even if
  artefacts already exist.
- `"force_stages": ["transcribe"]` — re-run the named stage and its
  downstream (transcribe forces summarize; extract forces transcribe +
  summarize).

`JUNCTURA_DEFAULT_FORCE_REDO` in `env/config.env` is the platform-wide
default when neither field is set on the request.

Summarizer output is idempotent per `(model_name, context_size, strategy)`:
re-running with the same knobs updates the row in place; changing any knob
creates a new `Summary`. An in-place re-run keeps the row's `created_at`
(first write) and bumps `updated_at` — check `updated_at` to tell whether a
summary is fresh. The API and the HTML viewer above treat the most recently
*updated* summary as the latest.

### Extractor tmpfs sizing

yt-dlp downloads into a `/tmp` tmpfs sized by `EXTRACTOR_TMPFS_SIZE` (default
`12G`). This caps the largest video you can ingest — anything larger than
`EXTRACTOR_TMPFS_SIZE / EXTRACTOR_DISK_HEADROOM` fails pre-flight before
bytes are fetched. Bump it for long videos; budget RAM, since tmpfs lives
there.

---

## Migrating legacy filesystem data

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

---

## Backup & restore

PostgreSQL + MinIO backup runs in a dedicated `junctura-backup` container behind
the `backup` Compose profile. Same image works on the host today, in CI
tomorrow, and as a K8s `CronJob` later — see
[`docs/architecture/backup.md`](docs/architecture/backup.md) for the full design,
prerequisites, env-var reference, and operational notes.

### Host prerequisites

Nothing new. You already have everything from "Fresh setup" above:
**Docker** (build + run the container), **SOPS + GPG** (decrypt secrets).
`age`, `pg_dump`, `pg_restore`, `mc`, `rsync`, `aws` and `jq` are all bundled
inside the `junctura-backup` image.

### One-time configuration

```bash
# 1. Build the backup image
./scripts/backup.sh build

# 2. Generate an age key pair (container-bundled — no host install needed)
docker run --rm --entrypoint age-keygen junctura-backup:latest > backup-age.key
chmod 600 backup-age.key

# 3. Copy the public key (age1...) into env/config.env as BACKUP_AGE_RECIPIENT
grep '^# public key:' backup-age.key

# 4. Copy the private key (AGE-SECRET-KEY-...) into env/secrets.env as
#    BACKUP_AGE_IDENTITY, single-quoted, then re-encrypt:
grep '^AGE-SECRET-KEY' backup-age.key
sops --encrypt env/secrets.env > env/secrets.env.sops

# 5. Stash backup-age.key off-host (1Password, encrypted USB, etc.) so a host
#    loss doesn't take the decryption key with it.
```

Optional knobs in `env/config.env`:
- `BACKUP_DIR` — where backups live on the host (default `~/junctura-backups`)
- `BACKUP_RETAIN` — how many snapshots to keep (default `7`, `0` = unlimited)

### Day-to-day commands

```bash
./scripts/backup.sh sync             # refresh working/ from live stack (incremental)
./scripts/backup.sh snapshot         # encrypt + archive working/ → snapshots/
./scripts/backup.sh ls               # list snapshots with sizes
./scripts/backup.sh restore /backup/snapshots/junctura-<UTC>.tar.zst.age
```

`sync` is read-only against the live stack and re-runnable. `snapshot`
operates on the last `sync`'d state, so the typical flow is `sync && snapshot`.
`restore` is **destructive** — it `pg_restore --clean`s the database and
`mc mirror --remove`s the buckets so they match the snapshot exactly,
including deleting objects added after the snapshot was taken.

Snapshots live under `$BACKUP_DIR/snapshots/` and are owned by `root` on the
host (the container runs as root). Use `sudo rm` or a throwaway container to
clean them up.

### Off-host replication (optional)

Both replication targets are off by default and need credentials configured
on first use.

**S3** — set AWS env vars on your shell (or in `env/secrets.env`):
```bash
export AWS_ACCESS_KEY_ID=...
export AWS_SECRET_ACCESS_KEY=...
export AWS_REGION=us-east-1
./scripts/backup.sh replicate s3 s3://my-bucket/junctura/
```

**rsync to NAS** — needs SSH credentials inside the container; see
[`docs/architecture/backup.md`](docs/architecture/backup.md) for the
SSH-agent mount pattern.
```bash
./scripts/backup.sh replicate rsync user@nas:/srv/junctura-backups/
```

### Object-level recovery (without a full restore)

The MinIO buckets have versioning enabled. If you only need to recover one
deleted/overwritten file, query its versions via `mc ls --versions
local/junctura-sources/<key>` and copy the version you want — no snapshot
required.

---

## Secrets management

### Edit secrets

In-place editor — decrypts to `$EDITOR`, re-encrypts on save:
```bash
sops env/secrets.env.sops
```

### View decrypted secrets

```bash
sops --decrypt --input-type dotenv --output-type dotenv env/secrets.env.sops
```

### Re-encrypt after manual edit

If you edited `env/secrets.env` directly:
```bash
sops --encrypt --input-type dotenv env/secrets.env > env/secrets.env.sops
git add env/secrets.env.sops
```

### Rotate GPG key

1. Generate or obtain the new key, get its fingerprint
2. Update `.sops.yaml` with the new fingerprint
3. Re-encrypt: `sops --rotate --in-place --add-pgp <NEW_FINGERPRINT> env/secrets.env.sops`
4. Commit `.sops.yaml` and `env/secrets.env.sops`

---

## Configuration

All non-secret configuration lives in `env/config.env` — committed to git, safe to share.

| File | Contents | Committed |
|---|---|---|
| `env/config.env` | All non-secret vars (models, timeouts, flags, endpoints) | Yes |
| `env/secrets.env` | Credentials and tokens only | No (gitignored) |
| `env/secrets.env.sops` | SOPS-encrypted secrets | Yes |
| `env/samples.env` | Secrets template with placeholder values | Yes |

See `env/config.env` inline comments for description of each variable.

---

## vLLM backend

Start the stack with vLLM inference:

```bash
./start.sh vllm         # start with vLLM
./start.sh vllm build   # rebuild and start with vLLM
```

Set the following in `env/config.env` (24 GB GPU example — RTX 4090):
```env
USE_VLLM_BACKEND=True
VLLM_MODEL=QuantTrio/Qwen3.5-9B-AWQ
VLLM_MODEL_MAX_CONTEXT_SIZE=65536
VLLM_EXTRA_ARGS=--language-model-only --trust-remote-code --gpu-memory-utilization 0.65
```

The `--gpu-memory-utilization 0.65` flag is required on a 24 GB GPU to leave headroom for the WhisperX transcriber running concurrently.

**For non-24 GB GPUs, see [`gpu_profiles.yaml`](gpu_profiles.yaml)** — that file holds tuned `VLLM_EXTRA_ARGS`, context size, and recommended model per benchmarked hardware. Copy the matching profile's `env` block into your `env/config.env`.

---

## Stack management

```bash
./start.sh              # start all services (default: up)
./start.sh restart      # stop then start
./start.sh build        # rebuild images and start
./start.sh down         # stop everything
./start.sh vllm         # start including vLLM inference server
./start.sh vllm build   # rebuild and start including vLLM
```

---

## Developer workflows

See [CLAUDE.md](CLAUDE.md) for Claude Code conventions (local vs shared
settings, slash commands, hooks).

### Data-model ERD

The canonical schema diagram at [`docs/architecture/data-model.md`](docs/architecture/data-model.md)
is auto-generated from `web/core/models.py`. Regenerate whenever you touch
the model:

```bash
./scripts/render_erd.sh           # rewrite the ERD block
./scripts/render_erd.sh --check   # fail fast if stale (CI / hook gate)
```

### Service-topology diagram

The service topology in [`docs/architecture/services.md`](docs/architecture/services.md)
is shipped as a pre-rendered SVG
([`docs/architecture/services.svg`](docs/architecture/services.svg)),
auto-generated from the union of `compose-dev.yml`,
`compose-vllm.yml`, and `docker-compose.monitoring.yml`. Generation
pipeline: `scripts/render_arch.py` (compose JSON → Mermaid block) →
`scripts/render_arch.sh` (Mermaid → SVG via the
`minlag/mermaid-cli` Docker image, which bundles Mermaid + headless
Chromium + the ELK layout engine). The hand-authored Message-flow
section in the same doc captures the dynamic pipeline.

The SVG is committed because GitHub's built-in Mermaid bundle doesn't
load ELK, so an inline Mermaid block on a 28-node graph rendered as
an unreadable wide-narrow strip. Pre-rendering bypasses GitHub's
renderer entirely.

```bash
./scripts/render_arch.sh           # rewrite services.md + services.svg
./scripts/render_arch.sh --check   # fail fast if either is stale
```

Requires Docker (already a hard dep of the rest of the stack); no
Node toolchain needed on the host. The mermaid-cli image is pinned in
`scripts/render_arch.sh` (`MERMAID_CLI_IMAGE=minlag/mermaid-cli:11.12.0`).

**Optional one-time pre-pull** to avoid a slow first commit:

```bash
docker pull minlag/mermaid-cli:11.12.0   # ~500 MB
```

Skippable — on a fresh machine without the image cached, the first
commit that stages a compose file will trigger the pull mid-hook
(~2–3 min). The script prints a heads-up before pulling so the
delay isn't silent.

### Launch inventory

[`docs/architecture/launch-inventory.md`](docs/architecture/launch-inventory.md)
is the canonical pre-launch audit doc — every file, secret, env var,
and compose include `start.sh` consumes at boot. The audit checklist
at the top of that doc is meant to be run top-to-bottom **before
every `./start.sh up | restart | build`**. The middle section is
auto-generated from `start.sh` + `.sops.yaml`:

```bash
python3 scripts/render_launch_inventory.py           # rewrite the autogen block
python3 scripts/render_launch_inventory.py --check   # fail fast if stale
```

The pre-commit hook fires this check whenever any of `start.sh`,
`.sops.yaml`, the three compose files, or the renderer itself is
staged.

### Running the tests

Unit tests live under `tests/` (plural) and run via `pytest`. They run
against sqlite in-memory and don't need the stack up.

```bash
python3 -m venv venv-test                       # one-time
venv-test/bin/pip install -r requirements/test.txt
venv-test/bin/pytest -q                         # the gate
```

Coverage and follow-up scope: [`docs/test-suite-plan.md`](docs/test-suite-plan.md).
Working agreement #3 in [CLAUDE.md](CLAUDE.md) requires a green
`pytest` run before pushing.

### Local dev stack (no NVIDIA GPU)

For a dev box without an NVIDIA GPU (e.g. an Apple Silicon Mac),
`scripts/local.sh` runs the **summarize path** — RabbitMQ, Postgres,
pgbouncer, `junctura-web`, `media-summarizer` — with the summarizer
pointed at an OpenAI-compatible LLM server on the host (oMLX,
LM Studio, llama.cpp server, …) through its vLLM code path. Overlay:
`compose-local.yml` on top of `compose-dev.yml`.

No GPG key or SOPS needed: on first run the script writes
`env/local.env` (gitignored) from `env/local.env.example` with
generated throwaway credentials. Set the host LLM block in it:

```env
LOCAL_LLM_ENDPOINT=http://host.docker.internal:18000/v1/   # host.docker.internal = the Mac
LOCAL_LLM_MODEL=Qwen3.5-9B-MLX-4bit                        # id from GET /v1/models
LOCAL_LLM_CONTEXT=16384
LOCAL_LLM_API_KEY=<the server's own API key, or "empty">
```

The summarizer's "vLLM" backend is really "any OpenAI-compatible
`/v1/chat/completions` server" (named after what production runs);
`compose-local.yml` maps the `LOCAL_LLM_*` values onto its `VLLM_*`
settings.

```bash
./scripts/local.sh build                     # build images + start
./scripts/local.sh logs media-summarizer     # follow a service
python3 scripts/local_smoke_summarize.py     # summarize smoke (below)
./scripts/local.sh down
```

`local_smoke_summarize.py` seeds a fixed synthetic transcript through
the worker API, triggers summarize twice via the RabbitMQ management
API, and checks the second run rewrites the same `Summary` row
(`created_at` kept, `updated_at` bumped) and that the HTML viewer
serves it. It bypasses extract + transcribe, so it is **not** a
substitute for `/smoke` before a push.

Not in the local stack: extractor + transcriber (CUDA-only
transcriber, MinIO images no longer on Docker Hub) and the monitoring
stack (DCGM needs the NVIDIA runtime) — see `docs/TODO.md`. Published
ports bind to `127.0.0.1` only.

### Git hooks

Versioned pre-commit hooks live in `.githooks/`. Activate them once per
clone:

```bash
git config core.hooksPath .githooks
```

Currently installed hooks:

- `pre-commit` — if `web/core/models.py` is staged, runs
  `render_erd.sh --check` and blocks the commit when the ERD is stale.
  If any of `compose-dev.yml`, `compose-vllm.yml`, or
  `docker-compose.monitoring.yml` is staged, runs `render_arch.sh
  --check` against the service-topology block in
  `docs/architecture/services.md`.

---

## Monitoring

Prometheus + Grafana observability stack — included in the default compose. See [MONITORING.md](MONITORING.md) for the full reference.

| Service | URL |
|---|---|
| Grafana | http://localhost:3000 |
| Prometheus | http://localhost:9090 |
| Alertmanager | http://localhost:9093 |
| GlitchTip | http://localhost:8989 |
| RabbitMQ management | http://localhost:15672 |

### Components

| Component | Purpose |
|---|---|
| Prometheus | Metrics scraping and storage |
| Grafana | Dashboards and visualisation |
| Alertmanager | Alert routing (Slack) |
| Loki + Promtail | Log aggregation |
| GlitchTip | Self-hosted error tracking (Sentry-compatible) |
| node-exporter | Host CPU, memory, disk, network |
| cAdvisor | Per-container resource usage |
| DCGM exporter | NVIDIA GPU utilisation, VRAM, temperature, power |
| ollama-exporter | Ollama model and VRAM metrics |

## License

Apache License 2.0 — see [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE).
