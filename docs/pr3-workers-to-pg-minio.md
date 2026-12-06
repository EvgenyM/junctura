# PR 3 — Workers to PostgreSQL + MinIO; remove host filesystem

*Target branch: `feat/workers-pg-minio` off `main` (post-PR#10).*

## Context and goal

PR #10 landed the Django service, monitoring, admin hardening, and PgBouncer. Workers
(extractor, transcriber, summarizer) still exchange data via the host filesystem mounted
into each container (`/home/${USER}`) and persist structured content (diarized JSON,
summary HTML) as files under `DATA_ROOT_PATH`. Django's result consumer captures only
status, not content.

**Goal of PR 3.** Eliminate the host filesystem as the pipeline's data bus. Workers read
and write **blobs in MinIO**, persist **structured content to PostgreSQL via the Django
API**, and chain via RabbitMQ with lean reference-only messages. Host-FS mounts and the
UID/`/etc/passwd` hacks disappear from the three worker services. `path_utils.py` is
retained for the one-off `migrate_filesystem` command only.

After PR 3, the pipeline is host-agnostic and ready for Kubernetes (tracked in
`project_future_k8s`).

**Source of truth for requirements:**
- `docs/architecture/platform-requirements.md` §"Phase 1: junctura infrastructure overhaul"
- Follow-up recorded in memory `project_session_apr15.md`: *"PR 3: refactor workers to
  write Transcription/Summary directly to PG+MinIO; consumer then persists content, not
  just status."*

---

## 1. Architecture

### Role of each component

- **RabbitMQ** remains the inter-service message bus. Workers continue to chain
  themselves from stage to stage (extractor → transcriber → summarizer → results). No
  Django dispatcher.
- **MinIO** holds binary blobs (source video, extracted audio). Workers read and write
  directly via the `minio` client.
- **PostgreSQL** holds all structured content: Transcription rows (diarized JSONB),
  Summary rows (text), and pipeline state (Job/Blob/ContentItem rows).
- **Django** is the glue: REST API for persistence and status transitions, cache check
  at submission time, terminal results consumer for pipeline-complete signals. It does
  **not** sit between stages in the critical path.

### Topology

```
POST /api/content {source_url, force?, force_stages?}
  ├─ compute content_id (MD5 of source_url)
  ├─ cache check: ContentItem + Jobs + Blobs/Transcription/Summary present?
  │   ├─ all complete + no force → return cached ContentItem, no enqueue
  │   ├─ partial (or force_stages) → reset matching Jobs, enqueue first missing stage
  │   └─ nothing (or force=true) → create rows, enqueue extract
  └─ publish to `extractor` queue: {content_id, source_url}

[extractor worker]
  PATCH /api/content/{cid}/jobs/extract {status=running, started_at, worker_id}
  yt-dlp → /tmp/{cid}.<ext>
  MinIO fput junctura-sources/{cid}/<filename>        ← durability barrier
  ffmpeg → /tmp/{cid}.mkv
  MinIO fput junctura-audio/{cid}.mkv
  rm /tmp/{cid}.*
  POST  /api/content/{cid}/blobs [{type=source_video,...},{type=extracted_audio,...}]
  PATCH /api/content/{cid}/jobs/extract {status=done, finished_at}
  publish `transcriber`: {content_id, audio_blob_key}

[transcriber worker]
  PATCH /api/content/{cid}/jobs/transcribe {status=running, ...}
  MinIO get_object(audio_blob_key) → stream → ffmpeg stdin → PCM → numpy  ← no FS
  transcribe → align → diarize (whisperx, numpy array reused across three stages)
  POST  /api/content/{cid}/transcriptions {content:[{speaker,text},...], model_name,
                                           language, speaker_count, segment_count}
  PATCH /api/content/{cid}/jobs/transcribe {status=done, finished_at}
  publish `summarizer`: {content_id}

[summarizer worker]
  PATCH /api/content/{cid}/jobs/summarize {status=running, ...}
  GET   /api/content/{cid} → latest Transcription.content
  summarize (existing langchain/simple/refine/map_refine logic unchanged)
  POST  /api/content/{cid}/summaries {raw_content, cleaned_content, model_name,
                                      context_size, strategy}
  PATCH /api/content/{cid}/jobs/summarize {status=done, finished_at}
  publish `results`: {content_id}

[results consumer in Django] (existing, reduced scope)
  on success:
    set ContentItem.processing_status = COMPLETED
    create processing_complete Notification
  on error (results.e queue):
    mark terminal Job failed (redundant with worker PATCH failure; defensive)
    set ContentItem.processing_status = FAILED
    create alert Notification
```

### Why this shape

- **Synchronous persistence before chaining** avoids the race where a downstream worker
  starts before PG has its input. The stage-done AMQP event pattern was considered and
  rejected for this reason.
- **Workers stay in control of flow** (autonomous pipeline per requirements doc).
  Django is glue, not dispatcher.
- **AMQP carries references only.** Transcription JSON (up to ~1 MB) and summary HTML
  travel once, from worker to Django via HTTP. No duplicate payloads in queue messages.

---

## 2. Django API surface

New endpoints (all require `Authorization: Bearer $WORKER_API_TOKEN` via middleware):

| Method | Path | Body | Behaviour |
|---|---|---|---|
| POST | `/api/content/{cid}/blobs` | list of `{blob_type, bucket, storage_key, size_bytes, content_type}` | bulk create. Idempotent per `(content_item, blob_type)` — 409 on duplicate returns existing. |
| POST | `/api/content/{cid}/transcriptions` | `{content, model_name, language, speaker_count, segment_count}` | create; also updates `ContentItem.language` and `ContentItem.duration_seconds` if derivable. |
| POST | `/api/content/{cid}/summaries` | `{raw_content, cleaned_content, model_name, context_size, strategy}` | always inserts. Unique constraint `(content_item, model_name, context_size, strategy)` — 409 on duplicate. |
| PATCH | `/api/content/{cid}/jobs/{stage}` | `{status, error?, started_at?, finished_at?, worker_id?}` | update in place. 404 if no Job row exists for that `(cid, stage)`. |

Existing endpoints changed:

- `POST /api/content` — gains `force: bool = False` and `force_stages: list[str] = []`
  in the request body. Logic reworked around the cache check (see §4). Remains open
  (no bearer required) for now; gated in the hardening PR.
- `GET /api/content/{cid}` — already exists. Returns latest Transcription with full
  `content` field (not truncated) so summarizer can consume it. Remains open (reads).

Auth middleware: `WorkerAuthMiddleware` checks `Authorization: Bearer <token>` against
`settings.WORKER_API_TOKEN` on the four write endpoints above. Missing/invalid → 401.
Token comparison via `secrets.compare_digest`. Don't log the header.

**Read endpoints go async** where Django's async ORM supports it cleanly (notably the
`GET /api/content/{cid}` path used by summarizer). Write endpoints stay sync — they're
transactional inserts that are simpler and already fast enough.

---

## 3. Worker changes

### `queues/queue_handler.py` (base class)

- Add an `ApiClient` helper wrapping `httpx.Client(base_url=settings.API_BASE_URL,
  headers={"Authorization": f"Bearer {WORKER_API_TOKEN}"}, timeout=30.0, http2=True)`.
  One instance per worker, reused across messages (connection pooling).
- Replace the current "publish to next queue after `process()`" pattern with:
  1. PATCH job → running (before `process`)
  2. `process(task_info)` — now returns the new message body for the next queue
  3. PATCH job → done (after `process` succeeds)
  4. publish next-queue message with the returned body
  
  On exception: PATCH job → failed, publish to `results.e`, re-raise for Sentry.
- The existing `update_task_status` / `message_status` chain is removed. Status travels
  via PG Job rows now. AMQP messages contain only what the next stage needs as input.
- New helper `publish_next(routing_key, body_dict)`.

### `queues/minio_client.py` (new)

- Thin wrapper around `minio.Minio` initialised from env (`MINIO_ENDPOINT`,
  `MINIO_ROOT_USER`, `MINIO_ROOT_PASSWORD`).
- Methods: `fput(bucket, key, local_path, content_type=None) -> size_bytes`,
  `fget(bucket, key, local_path)`, `stream(bucket, key) -> iterator[bytes]`,
  `stat(bucket, key) -> bool`.
- Used by both extractor and transcriber.

### `extractors/ytdl/...` (extractor worker)

- Download target: `/tmp/{content_id}.<ext>` (yt-dlp picks extension based on format).
- New env `EXTRACTOR_FORMAT_SELECTOR`, default
  `bestvideo[height<=1080]+bestaudio/best[height<=1080]`.
- Pre-download check: `shutil.disk_usage('/tmp').free >= 1.5 * expected_size` using
  yt-dlp's `filesize_approx` from `extract_info(download=False)`. Fail fast with a
  clear error if insufficient — Job gets marked failed with readable message.
- Upload source to MinIO (`junctura-sources/{cid}/<filename>`), recording `size_bytes`
  and `content_type`.
- ffmpeg extract audio to `/tmp/{cid}.mkv`, upload to MinIO (`junctura-audio/{cid}.mkv`).
- POST `/api/content/{cid}/blobs` with both entries.
- Delete both `/tmp` files in `finally`.
- Return `{content_id, audio_blob_key}` for the transcriber queue.
- Existing `media_file_size_bytes`, `download_duration_seconds`,
  `audio_extraction_duration_seconds`, `downloads_skipped_total` metrics stay.
  `downloads_skipped_total` now increments when the Job cache-check short-circuits
  (handled on the Django side — the worker never sees those messages because the API
  doesn't enqueue).

### `queues/transcriber_queue_handler.py`

- Remove `path_utils` imports.
- **Streaming decode** replaces `whisperx.load_audio(path)` × 3:
  ```python
  response = minio_client.stream(settings.MINIO_BUCKET_AUDIO, audio_blob_key)
  proc = subprocess.Popen(
      ["ffmpeg", "-nostdin", "-threads", "0", "-i", "pipe:0",
       "-f", "s16le", "-ac", "1", "-ar", "16000", "-"],
      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
  )
  for chunk in response:
      proc.stdin.write(chunk)
  proc.stdin.close()
  pcm, stderr = proc.communicate()
  if proc.returncode != 0:
      raise RuntimeError(f"ffmpeg failed: {stderr.decode(errors='replace')}")
  audio = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768.0
  ```
- Pass `audio` (numpy array) to `_transcribe(model, audio, batch_size)`,
  `_align(...)`, and `_diarize(...)` — all three whisperx entrypoints accept numpy
  arrays. Drop the three `audio_path` parameters.
- `TRANSCRIBER_FORCE_REDO` env var removed (replaced by API force semantics).
- POST `/api/content/{cid}/transcriptions` with diarized content + metadata.
- Return `{content_id}` for the summarizer queue.
- `torch.load` monkey-patch stays (see deferred refactors).

### `queues/summarizer_queue_handler.py`

- Remove `path_utils` imports and filesystem reads.
- `GET /api/content/{cid}` → read `transcriptions[0].content`.
- Run existing summarizer unchanged (Simple/LangChain/Refine/MapRefine).
- POST `/api/content/{cid}/summaries` with raw + cleaned content.
- Return `{content_id}` for the `results` queue.

### `queues/metrics.py`

- No changes required. All Prometheus metrics still fire from the same code paths.

---

## 4. Cache and force-redo semantics

### `POST /api/content` behaviour

```
content_id = md5(source_url)
item = ContentItem.get_or_create(content_id=..., defaults={...})

stages_by_type = {
    video: [extract, transcribe, summarize],
    audio: [extract, transcribe, summarize],
    text:  [chunk, summarize],
    ...
}
needed_stages = stages_by_type[content_type]

if payload.force:
    redo = set(needed_stages)
elif payload.force_stages:
    forced = set(payload.force_stages) & set(needed_stages)
    # forcing a stage also redoes downstream stages that depend on its output
    redo = forced | {s for s in needed_stages if depends_on(s, forced)}
else:
    redo = set()

for stage in needed_stages:
    job, _ = Job.update_or_create(
        content_item=item, stage=stage,
        defaults={
            status=PENDING, started_at=None, finished_at=None,
            error="", worker_id="",
        } if stage in redo or not _artifact_present(item, stage)
        else {},   # untouched if artifact present and not forced
    )

# Artifact checks
def _artifact_present(item, stage) -> bool:
    if stage == extract:
        return Blob.filter(content_item=item, blob_type=extracted_audio).exists() \
               and minio.stat(MINIO_BUCKET_AUDIO, f"{item.content_id}.mkv")
    if stage == transcribe:
        return Transcription.filter(content_item=item).exists()
    if stage == summarize:
        return Summary.filter(content_item=item).exists()
    ...

# Dispatch first non-done stage
first_pending = first(j for j in jobs ordered by stage sequence if j.status != DONE)
if first_pending is None:
    return {cached: true, content_item: ...}
publish(stage_to_queue(first_pending.stage), {content_id, source_url?, audio_blob_key?})
```

### Env knob

`JUNCTURA_DEFAULT_FORCE_REDO=false` in `env/config.env`. When `true`, the API treats
every submission as `force=true` regardless of the request body. Per-request flags
always override.

### Future-proofing for multi-user soft-links

The cache key is **content-level** (`content_id`). `ContentItem.source` is the
ingress-side provenance. Later PR can add a join table `UserContentInterest(user,
content_item, source)` for the soft-link semantics you described (same content requested
by multiple users → one ContentItem, multiple user-links, one pipeline run). Nothing in
PR 3 precludes that.

---

## 5. Compose changes (`compose-dev.yml`)

### Remove from `media-extractor`, `media-transcriber`, `media-summarizer`

```yaml
volumes:
  - /home/${USER}:/home/${USER}          # DELETE
  - /etc/passwd:/etc/passwd:rw           # DELETE
  - /etc/group:/etc/group:rw             # DELETE
user: ${DOCKER_UID}:${DOCKER_GID}        # DELETE
```

### Add to all three worker services

```yaml
environment:
  - MINIO_ENDPOINT=http://minio:9000
  - MINIO_ROOT_USER
  - MINIO_ROOT_PASSWORD
  - MINIO_BUCKET_SOURCES
  - MINIO_BUCKET_AUDIO
  - API_BASE_URL=http://junctura-web:8000
  - WORKER_API_TOKEN
depends_on:
  junctura-web:
    condition: service_healthy
  minio:
    condition: service_healthy
```

### Add to `media-extractor` only

```yaml
tmpfs:
  - /tmp:size=12G,mode=1777
environment:
  - EXTRACTOR_FORMAT_SELECTOR
```

Transcriber and summarizer get no tmpfs — they don't touch disk.

### `ollama` service

Keep `/home/${USER}` mount and `user:` override — Ollama's model cache lives there and
is out of scope for this PR. (Ollama is a downstream LLM provider, not a pipeline
worker.) This is one of the things the K8s migration will address later.

### `env/config.env` additions

```
EXTRACTOR_FORMAT_SELECTOR=bestvideo[height<=1080]+bestaudio/best[height<=1080]
MINIO_BUCKET_SOURCES=junctura-sources
MINIO_BUCKET_AUDIO=junctura-audio
JUNCTURA_DEFAULT_FORCE_REDO=false
API_BASE_URL=http://junctura-web:8000
```

### `env/config.env` removals

- `EXTRACTOR_FORCE_REDO` — removed (replaced by API force semantics)
- `TRANSCRIBER_FORCE_REDO` — removed

`DATA_ROOT_PATH`, `SOURCES_SUBCATALOGUE`, `AUDIO_SUBCATALOGUE`, `TEXT_SUBCATALOGUE`,
`SUMMARIES_SUBCATALOGUE` are **kept** — only `migrate_filesystem` still uses them.
Flagged for removal in a later cleanup once migration is historical.

### `env/secrets.env` (sops-encrypted)

```
WORKER_API_TOKEN=<random 48+ chars, generated once>
```

Mirror entry in `env/samples.env`.

---

## 6. Migrations

1. `0003_summary_unique_constraint.py` — add `UniqueConstraint(content_item,
   model_name, context_size, strategy)` on `Summary`. Data-preserving — de-dupes any
   existing rows by newest `created_at` before adding the constraint.
2. `0004_job_worker_id_started_at.py` — no-op if PR 2 already has these fields;
   otherwise backfill. (Confirm during implementation against current migrations
   directory.)

No destructive schema changes. Migrations are reversible.

---

## 7. Requirements files

### `requirements/extractor.txt`

```
pika
yt-dlp
ffmpeg-python
prometheus-client>=0.20.0
sentry-sdk>=2.0.0
minio>=7.2,<8.0          # new
httpx>=0.27,<1.0         # new
```

### `requirements/transcriber.txt`

```
whisperx==3.7.9
nvidia-ml-py
orjson
pika
prometheus-client>=0.20.0
sentry-sdk>=2.0.0
minio>=7.2,<8.0          # new
httpx>=0.27,<1.0         # new
```

### `requirements/summarizer.txt`

Add `httpx>=0.27,<1.0`. No MinIO dependency (summarizer reads transcription from PG via
API, not blobs from MinIO).

### `requirements/web.txt`

Unchanged (httpx not needed server-side; Ninja handlers are sync for writes, async-ORM
for reads uses the existing `psycopg` dep).

---

## 8. Dockerfiles

All three worker Dockerfiles already copy `queues/`. Add `COPY queues/minio_client.py`
implicitly through the existing `COPY queues/` directive. No Dockerfile structural
changes expected beyond the requirements refresh.

---

## 9. Client script + benchmarks

### `run_client.sh` / `test/pipeline_runner.py` — flipped to HTTP POST

Currently `pipeline_runner.py` publishes directly to the RabbitMQ `extractor` queue via
`pika`. That bypasses the cache check and force-redo logic — a hole.

PR 3 replaces the body of `pipeline_runner.py` with a `POST /api/content` call (using
`httpx` in the existing `venv-client`). `run_client.sh` stays as the user-facing entry
point; its arguments pass through. New optional flags on the shell wrapper:
`--force` and `--force-stages=<csv>` map to the request body fields.

Simplifications enabled by the flip:
- `run_client.sh` no longer needs `source env/secrets.env.sops` for RabbitMQ creds — it
  only needs `API_BASE_URL` (and nothing else; the POST endpoint is open).
- `requirements/client.txt` drops `pika`, adds `httpx` (or keeps `requests` if already
  there — verify in implementation).

This is the one place where the client could be broken by the switchover, so
verification covers it explicitly (§11).

### EXPERIMENTS.md — needs a note

Benchmark workflow today reads summaries from filesystem. After PR 3, summaries live in
PG. Either:

- Add `bin/export_summaries.py` — a one-off script that pulls summaries out of PG by
  `(content_id, strategy)` and writes them to disk in the old naming convention, so
  existing benchmark comparisons work.
- Or accept that benchmarks now query PG directly (via `docker exec junctura-postgres
  psql -c "COPY ... TO STDOUT"` or via the Django API).

Decision deferred until we actually need to re-run a benchmark. Not in PR 3 scope.

---

## 10. Implementation sequence

1. Migrations (Summary unique constraint).
2. `queues/minio_client.py` — shared MinIO helper.
3. Django API: four new write endpoints, bearer middleware, force-redo logic in
   `POST /api/content`, cache-check helper.
4. `queues/queue_handler.py` — base class refactor: API client, PATCH-based job state,
   lean next-queue publishing.
5. Extractor worker — MinIO uploads, tmpfs download, `EXTRACTOR_FORMAT_SELECTOR`.
6. Transcriber worker — streaming decode, single numpy array across stages, POST
   transcription.
7. Summarizer worker — GET transcription, POST summaries.
8. `compose-dev.yml` — remove mounts, add tmpfs, add env vars and depends_on.
9. `env/config.env` / `env/samples.env` / `env/secrets.env.sops` — add
   `WORKER_API_TOKEN`, format selector, bucket names, `API_BASE_URL`,
   `JUNCTURA_DEFAULT_FORCE_REDO`; remove `*_FORCE_REDO`.
10. Update `docker/web-entrypoint.sh` to keep the existing `consume_results` background
    launch (unchanged in role).
11. Flip `test/pipeline_runner.py` to `POST /api/content` via `httpx`; add `--force` /
    `--force-stages` pass-through to `run_client.sh`; update `requirements/client.txt`.
12. Smoke + long-benchmark verification (§11).

---

## 11. Verification

### Golden-path smoke (short benchmark)

1. `./start.sh build` — all services come up healthy. No permission errors in worker
   logs. `docker inspect` shows no `/home/${USER}` mount on workers.
2. `curl -X POST http://localhost:8000/api/content -H 'Content-Type: application/json'
   -d '{"source_url": "https://www.youtube.com/shorts/sXPONXB8WCo"}'` — returns `{content_id, jobs: [pending]}`.
3. Watch worker logs — no `/home/`, no `DATA_ROOT_PATH`, only `/tmp` (extractor) and
   MinIO fetches (transcriber).
4. `mc ls local/junctura-sources/{cid}/` and `local/junctura-audio/{cid}.mkv` — both
   present.
5. `curl http://localhost:8000/api/content/{cid}` — returns populated `blobs`,
   `transcriptions`, `summaries`.
6. `docker exec junctura-postgres psql -U junctura -d junctura -c "select
   content_id, processing_status from content_items"` — one row, `completed`.

### Cache behaviour

7. Re-submit the same URL with no flags — response includes `cached: true`, no
   worker activity. `POST` returns quickly.
8. Re-submit with `force_stages: ["summarize"]` — extract and transcribe Jobs stay
   DONE, summarize Job goes PENDING, summarizer picks up the work, **new** Summary row
   appended (not replacing the first).
9. Re-submit with `force: true` — all three Jobs reset, full pipeline re-runs, new
   Summary row added.
10. Submit a URL that's 90% processed (simulate: delete the Summary row, re-submit) —
    only summarize stage re-runs.

### Auth

11. `curl -X POST http://localhost:8000/api/content/{cid}/blobs ...` without bearer →
    401. With bearer → 200.

### Client script

12. `./run_client.sh https://www.youtube.com/shorts/sXPONXB8WCo` on a fresh `content_id`
    → pipeline runs end-to-end; same URL re-invoked returns `cached: true` and no
    worker activity. `./run_client.sh --force-stages=summarize <url>` re-runs only the
    summarize stage. No RabbitMQ credentials required on the client side.

### Long-benchmark (Neuralink ~3h)

13. Full pipeline runs to completion.
14. `docker stats` during run — extractor's tmpfs peak stays under 8 GB; transcriber's
    memory stays under ~5 GB during decode.
15. `mc du local/junctura-sources/` grows by the expected ~4–6 GB.
16. Summary row present; content matches benchmark expectations at the strategy level
    (not a quality check — that's for experiment runs).

### Teardown check

17. `docker compose down && docker compose up` — PR 3 data survives (PG volume + MinIO
    volume unchanged).

---

## 12. Risks

| Risk | Mitigation |
|---|---|
| Transcriber OOM from holding full numpy array for very long videos | 3h at 16 kHz mono float32 ≈ 700 MB — fine for 32+ GB host RAM. Document the upper bound in `EXPERIMENTS.md`. If ever an issue, switch transcriber to chunked decode. |
| MinIO transient failure during extractor upload | yt-dlp has already written the source; we retry the MinIO upload with `urllib3`-style exponential backoff (3 attempts) before failing the Job. |
| Worker loses connection to Django mid-run | `httpx` timeouts (30s per call) + one retry on 5xx/connection errors. On second failure, PATCH job=failed at the next opportunity or rely on RabbitMQ requeue via ack failure. Accept that in the worst case a Job is stuck `running` until manually cleaned — `bin/reap_stuck_jobs.py` helper deferred to hardening PR. |
| Django is a synchronous bottleneck under high concurrent load | Not realistic for single-user. Gunicorn scale path exists (workers × threads). Async read endpoints already help for the summarizer GET. |
| `/tmp` fills up on the extractor host | Pre-flight `disk_usage` check fails fast with a clear error. Tmpfs means `/tmp` lives in RAM — out-of-memory fails before out-of-disk does. |
| Streaming `ffmpeg` hangs on malformed input | `subprocess.communicate()` with a timeout (10 min — covers 3h audio easily). On timeout: terminate, mark Job failed. |
| Bearer token leaks via log | Don't log `Authorization` header; Django `LOGGING` filter confirms. Token in env only, never in arguments. |
| Transcription >1 MB corner case (dense multi-speaker podcast) | PG handles JSONB up to 1 GB. API accepts body up to 10 MB via Ninja config (default is 2.5 MB — bump). |

---

## 13. What's in PR 3 vs later

| Item | PR 3 | Later |
|---|---|---|
| Blobs to MinIO | yes | |
| Transcription + Summary to PG via API | yes | |
| Workers chain, Django is glue | yes | |
| Remove `/home/${USER}` + UID mounts on workers | yes | |
| Streaming audio decode (transcriber) | yes | |
| `WORKER_API_TOKEN` bearer auth on writes | yes | |
| Cache + force-redo API semantics | yes | |
| `Summary` unique constraint | yes | |
| `run_client.sh` / `pipeline_runner.py` → HTTP POST | yes | |
| Remove `DATA_ROOT_PATH` chain (after migration complete) | | cleanup PR |
| CORS lockdown + `/metrics` gating + client auth | | hardening PR |
| Per-worker tokens (least privilege between workers) | | hardening PR |
| `bin/reap_stuck_jobs.py` | | hardening PR |
| `bin/export_summaries.py` for benchmarks | | on demand |
| Async workers end-to-end (`aio-pika`) | | only if profiling shows need |
| Ollama service de-hosting | | K8s migration scope |
| Soft-link multi-user content sharing | | Phase 2 |

---

## 14. Deferred / orthogonal items (cross-references)

- `project_future_refactors.md` — monitoring decoupling, real tokenizer, `torch.load`
  workaround removal. None touched here.
- `feedback_run_client.md` — `run_client.sh` stays callable; benchmark workflow
  continues to function (though results now land in PG).
- `feedback_platform_not_pipeline.md` — nothing in PR 3 is pipeline-specific that
  would block Phase 2 source types. The `stage_map` in `submit_content` already keys
  off `ContentType`; text/structured types will fill in later with their own stages.
- `reference_grafana_credentials.md` — no Grafana dashboard changes in PR 3; existing
  panels for junctura-web, postgres, pgbouncer, minio keep working.

---

## 15. Open questions to resolve during implementation (not blocking)

- Whether to bump Ninja's max request body size globally or just on the
  `/transcriptions` endpoint (affects 3h+ podcast corner case).
- Whether to add a simple `POST /api/content/{cid}/reprocess` convenience endpoint as
  sugar over `POST /api/content {force: true, source_url: ...}` — probably yes for the
  admin UI, but marginal.
