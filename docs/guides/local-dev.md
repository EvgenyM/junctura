# Local dev stack (no NVIDIA GPU)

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
