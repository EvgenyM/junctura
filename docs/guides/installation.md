# Installation (NVIDIA GPU host)

The full stack — extract → transcribe → summarize, plus monitoring — on a
Linux host with an NVIDIA GPU (validated on an RTX 4090, 24 GB) and Docker
with the NVIDIA Container Toolkit. No NVIDIA GPU? The
[local dev stack](local-dev.md) runs the summarize path against an LLM on
your own machine.

## 1. Prerequisites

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

Or give each machine its own key: list every fingerprint, comma-separated,
on each `pgp:` line, import the new machine's *public* key on a machine
that can already decrypt, and re-encrypt there:
```bash
gpg --import new-machine.pub.asc
sops updatekeys -y --input-type dotenv env/secrets.env.sops
sops updatekeys -y --input-type binary env/cookies.sops
```

## 2. Configuration

Open `env/config.env` and fill in the deployment-specific placeholders:

```bash
DATA_ROOT_PATH=~/your-data-directory   # where pipeline data is stored
OLLAMA_MODEL=qwen3.5:9b                # model you have pulled in Ollama
VLLM_MODEL=QuantTrio/Qwen3.5-9B-AWQ   # model for vLLM mode
```

All other values in `config.env` have sensible defaults and can be left as-is.

## 3. Secrets

Create `env/secrets.env` from the template and fill in real values:

```bash
cp env/samples.env env/secrets.env
# edit env/secrets.env with your actual credentials
```

Secrets required:

| Variable | Description |
|---|---|
| `HF_TOKEN` | HuggingFace token (for gated models) |
| `BROKER_USER` / `BROKER_PW` | RabbitMQ credentials: the broker's only user. Pick your own; unset, it falls back to `guest` / `guest` |
| `GF_SECURITY_ADMIN_USER` / `GF_SECURITY_ADMIN_PASSWORD` | Grafana admin credentials |
| `GLITCHTIP_DB_PASSWORD` / `GLITCHTIP_SECRET_KEY` | GlitchTip error tracking |
| `GLITCHTIP_BOOTSTRAP_EMAIL` / `GLITCHTIP_BOOTSTRAP_PASSWORD` | GlitchTip account the auto-bootstrap registers on first launch (sign-up is otherwise closed) |
| `SLACK_WEBHOOK_URL` | Slack alerts (set to `None` to disable) |
| `GLITCHTIP_DSN` | Optional override; leave empty for auto-bootstrap to populate via shared volume |
| `VLLM_API_KEY` | vLLM API key (set to `empty` if not using auth) |

Encrypt before committing:
```bash
sops --encrypt --input-type dotenv env/secrets.env > env/secrets.env.sops
git add env/secrets.env.sops
```

## 4. yt-dlp cookies

Required for age-restricted or login-gated sources:
```bash
# Place your cookies file at:
extractors/ytdl/cookies/.cookies
```

## 5. Start the stack

```bash
TRANSCRIBER_HF_HUB_OFFLINE=0 ./start.sh build   # first run: build, start, allow model downloads
./start.sh                                      # subsequent runs (transcriber back offline)
```

> [!NOTE]
> **First run may take a while** — workers download ~1.9 GB of models on the
> first transcribe job (WhisperX ~1.5 GB and pyannote ~80 MB from
> huggingface.co, wav2vec2 ~360 MB from `download.pytorch.org`). Once cached
> they're auto-seeded into MinIO's `junctura-models` bucket, so subsequent
> rebuilds pull from MinIO in seconds and snapshot/restore preserves the
> registry.
>
> The transcriber runs with Hugging Face offline mode on by default, so
> without `TRANSCRIBER_HF_HUB_OFFLINE=0` the first transcribe job fails with
> "Cannot find an appropriate cached snapshot folder". Let one transcribe job
> finish (e.g. submit a short video, see the [usage guide](usage.md)), then
> run a plain `./start.sh`.
>
> **Known cold-cache caveat.** RabbitMQ's default 30-min consumer ack timeout
> will kill the transcriber's channel mid-job if the wav2vec2 cold download
> runs long on a slow link, surfacing as a `ChannelWrongStateError` crash.
> The bytes still land in the `hf-cache-transcriber` and
> `torch-cache-transcriber` named volumes — just re-run the same job and the
> second attempt completes in under a minute, seeding MinIO for everyone
> else.

## Next steps

- [Usage](usage.md) — submit content, view results, re-run stages, manage the stack
- [Configuration](configuration.md) — LLM backend and GPU profiles, secrets, sizing;
  [network exposure](configuration.md#network-exposure) if you open the UIs from another machine
- [Monitoring](monitoring.md) and [Backup & restore](backup-restore.md)
- Before every launch: the [launch inventory](../architecture/launch-inventory.md) audit
