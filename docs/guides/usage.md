# Usage

## Submitting content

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

The page shows the most recently updated summary in a reading layout
(light and dark), with its source, model, strategy and update time above
it. The Django admin's `/admin/core/summary/.../change/` form is an
*editor*: it shows the stored HTML escaped inside a textarea.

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

## Managing the stack

```bash
./start.sh              # start all services (default: up)
./start.sh restart      # stop then start
./start.sh build        # rebuild images and start
./start.sh down         # stop everything
./start.sh vllm         # start including vLLM inference server
./start.sh vllm build   # rebuild and start including vLLM
```
