---
description: Run the junctura end-to-end pipeline smoke (extract → transcribe → summarize) on a canonical YouTube URL. Argument required — short or long.
argument-hint: short | long
---

# /smoke — end-to-end pipeline smoke

Submits a canonical YouTube URL through the junctura pipeline, polls until terminal, and verifies a non-empty summary was produced. Working agreement #3 requires a passing smoke before `git push`.

The user's argument is: **$ARGUMENTS**

## Pinned URLs

| arg     | URL                                              | typical wall time | hard timeout |
|---------|--------------------------------------------------|-------------------|--------------|
| `short` | https://www.youtube.com/shorts/sXPONXB8WCo       | ~2–5 min          | 8 min        |
| `long`  | https://www.youtube.com/watch?v=Kbk9BiPhm7o      | ~15–30 min        | 45 min       |

If `$ARGUMENTS` is empty, ask which one — do not guess.
If `$ARGUMENTS` is anything other than `short` or `long`, stop with an error.

## Procedure

### 1. Verify stack is up

```bash
docker ps -a --format '{{.Names}}\t{{.Status}}'
curl -fsS http://localhost:8000/api/content?limit=1 -H 'Accept: application/json' >/dev/null
```

Use `docker ps -a` (not bare `docker ps`) so `Exited` workers show.

Required to be present and `Up`:
- `junctura-web` *(must be `(healthy)`)*, `junctura-postgres`, `junctura-minio`, `rabbitmq`
- one each of `junctura-extractor`, `junctura-transcriber`, `junctura-summarizer`
- `ollama-server` **or** a vLLM container, depending on backend

**Auto-recovery for Exited workers.** If any of `junctura-extractor`, `junctura-transcriber`, `junctura-summarizer` is `Exited`, run `docker start <name>`, wait ~10s, then re-check `docker ps`. If it comes back `Up`, continue without asking — these workers are stateless message consumers; a restart is safe and reversible. If it re-exits, dump `docker logs --tail 80 <name>` and stop with the error.

**Auto-recovery for Ollama GPU/NVML failure.** After confirming `ollama-server` is `Up`, check GPU health:
```bash
docker exec ollama-server nvidia-smi
```
If the output contains `Failed to initialize NVML`, run `docker restart ollama-server`, wait ~10s, re-check. NVML breakage in the Ollama container is a known side-effect of a dGPU power-cycle on the host; a restart restores GPU access and is safe and reversible. If it still reports NVML failure after restart, stop and tell the user. Do the same check for `junctura-transcriber` and `junctura-summarizer` — if they show NVML failure, restart them too.

For stateful services (`junctura-postgres`, `junctura-minio`, `junctura-web`, `rabbitmq`): do **not** auto-restart. If any are missing or unhealthy, or the API ping fails, stop and tell the user "Stack is not up — bring it up with `./start.sh` (or `./start.sh vllm`) first." Full stack bring-up is a multi-minute operation with side effects (cookies decrypt via sops, model load) and needs the user's explicit trigger.

### 2. Submit the URL

Record the submit time (UTC) immediately before submitting — step 4 uses it to prove the summary is fresh:

```bash
date -u +%Y-%m-%dT%H:%M:%SZ
./run_client.sh <URL>
```

Capture the `Content ID:` line from stdout. Forward the full output to the user.

If the response prints `(cached — no new jobs created)`, no new pipeline run happened. Tell the user and ask whether to re-run with `--force` (which rewrites existing rows). Don't force without confirmation.

### 3. Poll for terminal status

Every 10 seconds, fetch the pipeline status **and** tail Loki for new log lines from all pipeline containers.

**Status poll:**
```bash
curl -fsS "http://localhost:8000/api/content/<content_id>" -H 'Accept: application/json'
```
Use Python (not jq) to parse — log content may contain control characters that break jq. Print a one-line update only when a job changes state (e.g. `extract: done → transcribe: running`). Do not spam every poll.

**Loki log tail (run each poll cycle):**
```bash
curl -sG "http://localhost:3100/loki/api/v1/query_range" \
  --data-urlencode 'query={container=~"junctura-(extractor|transcriber|summarizer|vllm)"}' \
  --data-urlencode "start=<previous_poll_ns>" \
  --data-urlencode "end=$(date +%s%N)" \
  --data-urlencode "limit=50" \
  --data-urlencode "direction=forward"
```
Parse the result with Python and print each log line prefixed with its container name. Advance `start` to the latest seen timestamp after each poll. This gives cross-container visibility — model downloads, tiktoken errors, Ollama connection failures all surface here without switching between `docker logs` calls.

Stop polling on terminal `processing_status`: `completed`, `failed`, `partial`. Stop also on the hard timeout for the chosen URL — print the last status snapshot and fail.

### 4. Verify pass / fail

PASS requires **all** of:
- `processing_status == "completed"`
- `summaries` is non-empty
- The latest summary — `summaries[0]`; the API lists summaries most-recently-updated first — has `updated_at` at or after the submit time recorded in step 2
- That summary's `cleaned_content` (or `raw_content` if cleaned is empty) has length > 100 chars

Check `updated_at`, not `created_at`. Summaries are upserted on `(model_name, context_size, strategy)`, so a re-run with the same knobs rewrites the existing row in place and `created_at` keeps the first-run time. An `updated_at` older than the submit time means the summarize stage never wrote this run — FAIL, even if every job reports `done`.

Anything else is FAIL — including `partial`. Don't smudge "partial" into "passed with warnings"; the smoke is a binary gate.

Print:
```
SMOKE [short|long]: PASS
  content_id: <id>
  total wall:  Xm Ys
  summary:     N chars (cleaned), updated_at <timestamp>
```

For FAIL, include `processing_status`, the failed job's `stage`, and any `error_message` field present on the job.

## Notes

- The two URLs are pinned here; this is their canonical home. If you need to test a different URL, call `./run_client.sh <other-url>` directly — that's not what this command is for.
- Verification rule: do not claim PASS without running step 4's checks against fresh API output. A run without verification is not a smoke.
