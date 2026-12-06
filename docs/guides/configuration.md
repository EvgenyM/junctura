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
