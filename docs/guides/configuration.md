# Configuration

## Configuration files

All non-secret configuration lives in `env/config.env` — committed to git, safe to share.

| File | Contents | Committed |
|---|---|---|
| `env/config.env` | All non-secret vars (models, timeouts, flags, endpoints) | Yes |
| `env/secrets.env` | Credentials and tokens only | No (gitignored) |
| `env/secrets.env.sops` | SOPS-encrypted secrets | Yes |
| `env/samples.env` | Secrets template with placeholder values | Yes |

See `env/config.env` inline comments for description of each variable.

## Network exposure

The stack's published ports (web app and API, Grafana, Prometheus, MinIO,
RabbitMQ, Ollama and the rest) listen on `127.0.0.1` by default, so only the
host itself can reach them. `PUBLISH_ADDRESS` in `env/config.env` changes
that:

| `PUBLISH_ADDRESS` | Reachable from |
|---|---|
| `127.0.0.1` (default) | this machine only |
| one interface's IP, e.g. the host's Tailscale address | that network only; the address must exist when the stack starts |
| `0.0.0.0` | every network the host is on |

Several services have no login of their own (the API, Ollama, Prometheus,
Loki, Alertmanager), so widen this only on a network you trust: see
[`SECURITY.md`](../../SECURITY.md). Host firewalls such as ufw don't filter
Docker-published ports. Containers reach each other over Docker networks
whatever the setting, and a change applies on the next `./start.sh`.

To use the UIs from another machine without widening it, tunnel the ports
you need:

```bash
ssh -L 8000:localhost:8000 -L 3000:localhost:3000 <host>
# then open http://localhost:8000 (summaries) and http://localhost:3000 (Grafana)
```

## LLM backend

Summaries come from Ollama (default) or vLLM. The vLLM backend talks to any
OpenAI-compatible `/v1/chat/completions` server — the [local dev stack](local-dev.md)
uses that to reach an LLM on a Mac. Validated on an RTX 4090:

- **vLLM (recommended):** `QuantTrio/Qwen3.5-9B-AWQ`, ctx=65536, `--gpu-memory-utilization 0.65`
- **Ollama:** `qwen3.5:9b` (Q4_K_M), ctx=16384
- See `gpu_profiles.yaml` for full benchmark data per GPU/model combination.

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

**For non-24 GB GPUs, see [`gpu_profiles.yaml`](../../gpu_profiles.yaml)** — that file holds tuned `VLLM_EXTRA_ARGS`, context size, and recommended model per benchmarked hardware. Copy the matching profile's `env` block into your `env/config.env`.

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

## Extractor tmpfs sizing

yt-dlp downloads into a `/tmp` tmpfs sized by `EXTRACTOR_TMPFS_SIZE` (default
`12G`). This caps the largest video you can ingest — anything larger than
`EXTRACTOR_TMPFS_SIZE / EXTRACTOR_DISK_HEADROOM` fails pre-flight before
bytes are fetched. Bump it for long videos; budget RAM, since tmpfs lives
there.
