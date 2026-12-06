# Deferred follow-ups

Non-blocking items carried over from prior PR reviews. Each entry names
the review thread that raised it so the history is recoverable.
Entries are removed once shipped — `git log -p -- docs/TODO.md` has the
full record, including the root-cause write-ups of closed items.


## PR 3 follow-ups

Reconstructed from this file's prior headlines and PR history (originals
were lost on a machine migration). Cookie hot-swap (PR #16) and
storage-key consistency (PR #15) shipped and were removed.

- **`processing_status` rollup edge cases** — `ContentItem.processing_status`
  derivation when `Job`s are in mixed states (failed + done, partial
  `force_stages`, etc.). Status: open.
- **Worker crash mid-job loses the message.** The restart half of the
  original "worker auto-restart" item is done: extractor, transcriber
  and summarizer all run `restart: unless-stopped` (`compose-dev.yml`).
  The supervisor half is not. Each worker declares its queue
  `auto_delete=True` (`queues/queue_handler.py` `listen()`), and
  publishes are fire-and-forget (`queues/amqp_connection_manager.py`,
  no `mandatory` flag, no alternate exchange). So on a hard crash
  (OOM, segfault, container kill) RabbitMQ deletes the queue when the
  last consumer disconnects — the in-flight message and anything
  queued behind it go with it — and anything published to that
  routing key until the restarted worker re-declares is dropped as
  unroutable. The `Job` row is left `running` with no reaper.
  Graceful failures are fine (caught, acked, reported on `results.e`).
  Likely fix: durable non-auto-delete queues (+ persistent delivery
  mode), plus a stale-`running` Job sweep. Found by code reading
  2026-12-06, not yet reproduced. Status: open.
- **vLLM-mode stickiness** — selecting vLLM vs Ollama backend should
  persist across `start.sh` invocations cleanly. Status: open.
- **"vLLM" backend is misnamed.** `USE_VLLM_BACKEND` / `VLLM_ENDPOINT` /
  `VLLM_API_KEY` (and the "Sending prompt to vLLM" log line) actually
  mean "any OpenAI-compatible `/v1/chat/completions` server" — the local
  stack drives oMLX through it. Rename to a backend-neutral name (e.g.
  `LLM_BACKEND=ollama|openai`, `OPENAI_COMPAT_*`) when touching the
  backend switch for the stickiness item above; `compose-local.yml`
  already hides it behind `LOCAL_LLM_*`. Status: open.

## Other open items

- **MinIO images are gone from Docker Hub.** `minio/minio` and
  `minio/mc` (both `:latest` in `compose-dev.yml`) return 404 on
  hub.docker.com and "pull access denied" from `docker pull`;
  `quay.io/minio/*` answers 401. Checked 2026-12-06. The GPU host only
  keeps working because the images are cached: an image prune, a
  `docker compose pull`, or a fresh box breaks storage, minio-init and
  the backup flow. Stopgap: on the GPU host, `docker save` the cached
  `minio/minio` + `minio/mc` images somewhere safe and pin them by
  digest. Real fix: pick a maintained source (a self-built image from
  the MinIO source tree, or a maintained fork / S3-compatible
  alternative) and validate with `/l3-validate`. Also blocks MinIO in
  the local no-GPU stack. Status: open, urgent.
- **Simple summarizer swallows non-200 LLM responses.**
  `SimpleSummarizer.query_ollama_endpoint` prints the error and returns
  `""` on any non-200 (both backends), so a bad key, wrong model id or
  a 5xx produces an empty or garbage summary while the job is marked
  `done`. `/smoke`'s >100-chars check is the only guard. Raise instead,
  so the job fails and `results.e` notifies. (Found while wiring the
  local stack: before `feat/local-mac-stack`, the simple strategy and
  the cleanup pass never sent `VLLM_API_KEY` at all.) Status: open.
- **`content_type: "text"` submissions 500.** `STAGE_MAP_BY_TYPE`
  maps text to `[CHUNK, SUMMARIZE]` but `STAGE_TO_QUEUE` has no
  `CHUNK` entry, so `submit_content_internal` raises `KeyError` on
  dispatch (`web/core/pipeline.py`). Phase 2 territory — fix when the
  text-feed path lands. Status: open.
- **Local no-GPU stack: add extract + transcribe.** `scripts/local.sh`
  covers the summarize path only. Full local pipeline needs: a
  `TRANSCRIBER_DEVICE` knob (`queues/transcriber_queue_handler.py`
  hardcodes `device = "cuda"`; CPU wants `TRANSCRIBER_COMPUTE_TYPE=int8`),
  an arm64/CPU transcriber image (today `nvidia/cuda` base), an
  `HF_TOKEN` for the gated pyannote model, a MinIO image (see above),
  YouTube cookies for the extractor, and ~12 GB for Docker Desktop.
  Status: open.
- **Expand unit-test coverage.** First wave shipped — see
  `docs/test-suite-plan.md` for what landed and the deferred list
  (`submit_content_internal` end-to-end, worker `process()` methods,
  routers other than content, `scripts/model_cache.py` pure helpers,
  Django admin). Pick the next slice when you have a reason — e.g.
  before refactoring `submit_content_internal`, or when adding a
  new router that needs the same happy-path proof.
- **CI/CD pipeline.** Run `pytest -q` + `render_erd.sh --check` +
  `render_arch.sh --check` + `render_launch_inventory.py --check` on
  every PR via GitHub Actions (or equivalent). Today the gates only fire locally via the pre-commit
  hook + working agreement #3 — a forgotten run still slips through
  if someone bypasses both. The renderer drift gates need Docker
  available (mermaid-cli image); pytest is host Python only.
  See `docs/test-suite-plan.md` "Out of scope" for context on why
  this didn't ship with the unit-test suite.
- **vLLM FA2 dtype-mismatch bug** — parked from a vLLM bring-up
  session; needs a minimal repro before filing upstream.
- **A5000 benchmark values in `gpu_profiles.yaml`** — empty placeholders
  exist; fill in measured numbers from the laptop dev box.
- **Re-add the old GPG key as a second SOPS recipient** — for sops file
  recoverability across machine migrations. Also add the dev Mac's key:
  today only the GPU host's key (`.sops.yaml`) can decrypt, so
  `start.sh` can't run on the Mac (hence the SOPS-free `scripts/local.sh`).
- **README screenshot.** Add a screenshot or short GIF of the summary
  viewer near the top of `README.md`; visuals carry first impressions on
  the public repo. The no-GPU local stack can produce one today
  (`/content/<id>/summary/` after `scripts/local_smoke_summarize.py`,
  synthetic transcript); a real one comes from the GPU host after the
  next `/smoke short`. Check it shows no personal data before it goes
  public.
- **Hardening before exposing the stack beyond the host.** Three
  deliberate shortcuts are safe only while `junctura-web` is reachable
  from the host / docker network alone — and today it isn't, by
  default: the full stack publishes every port on all interfaces
  (`compose-dev.yml`: web 8000, Ollama 11434, MinIO 9001/9002, RabbitMQ;
  monitoring UIs in `docker-compose.monitoring.yml`), so anything on the
  LAN can reach them unless the host is firewalled. Binding them to
  `127.0.0.1` like `compose-local.yml` does is the cheap first step
  (needs a GPU-host check that Prometheus scraping and the worker →
  web paths, which stay on the docker network, are unaffected). The
  shortcuts: `CORS_ALLOW_ALL_ORIGINS = True`
  (`web/junctura/settings.py`, `FIXME(prod)`), unauthenticated
  `/metrics` (`web/junctura/urls.py`, `FIXME(prod)` — needs a proxy
  strip or an auth/IP-allowlist that still lets Prometheus scrape),
  and `/content/<id>/summary/` serving model-generated HTML unsanitised
  (`web/core/views.py`). Do all three together, before any external
  exposure — not piecemeal.
