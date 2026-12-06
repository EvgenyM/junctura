# Personal Awareness Platform — Vision and Requirements

*Captured: 2026-04-06. Status: brainstorm / requirements / pre-implementation.*

---

## Origin

Started as a practical personal tool: too many interesting but time-consuming podcasts and video content to watch, not enough time. junctura was built to ingest video/audio, transcribe, and produce a dense summary — reducing the cost of staying informed without requiring the time investment of actually watching.

The vision then evolved naturally: the same problem exists everywhere. Emails accumulate. Slack threads go unread. News feeds are overwhelming. Articles get bookmarked and never opened. The underlying need is universal — **reduce the cost of staying informed and acting on what matters**.

This document captures both the broader platform vision and the immediate junctura infrastructure overhaul that serves as its foundation.

---

## Platform vision

An agentic personal awareness layer that:

1. **Ingests** from all information sources a person relies on — personal and professional, real-time and historical
2. **Transforms** raw content into a form ready for LLM/VLM/ML consumption — normalised, enriched, embedded
3. **Serves** as a unified data layer for assistants, decision-making tools, prioritisation engines, and reminders

The key word is *personal*. This is not a generic data pipeline — it needs a model of the user: their interests, active projects, the people they care about, their current context. Without that, you can summarise but you cannot prioritise or flag importance. That distinction matters architecturally (see section below on the relevance layer).

Privacy is a hard constraint. Aggregating email, health data, corporate communications, and personal messages into one system makes self-hosting non-negotiable. No third-party services touch the raw data.

---

## Direction update — correlated streams, first use case *(2026-12-06)*

The platform's role sharpened: a data hub that connects to any stream and **correlates streams with each other**, rather than digesting each one in isolation. Target sources for the first use case: personal calendar, project boards, issue trackers, reporting tools.

**First use case — an Eisenhower matrix of priorities and follow-ups**, built from the boards and issue trackers and placed on urgent × important using what the other streams know. Candidate signals: due dates and calendar commitments for urgency; explicit priorities, project membership and who is waiting on whom for importance; items that went quiet for follow-ups. It is one example, not the product — the end goal is a personal assistant built on the correlated data.

**What this changes in the plan below:**
- Phase 4 sources (calendar, project management, issue trackers) — plus reporting tools — move ahead of Phases 2–3 for this use case.
- Correlation needs cross-source links in the canonical data model (§2) from the start — the same person, project or deliverable seen in a calendar event, a ticket and a report. "Relationships" stops being optional metadata.
- The relevance layer (§4) arrives earlier than "Phase 3 or later", in a narrow form: importance from explicit structure (priorities, due dates, project membership, meeting attendees) rather than an inferred model of the user. Open question: where that narrow version ends and the full layer begins.

**Name.** *Junctura* — Latin for "a joining"; Horace's *callida iunctura* is familiar things placed together so they yield a new meaning. Earlier names: cephmind, briefly MindGuard.

---

## Information sources — taxonomy and phases

Sources are ordered by ingestion complexity, auth burden, and data sensitivity. This is the natural implementation sequence.

### Phase 1 — Video and audio *(current, junctura)*
YouTube, podcasts, video calls, recorded meetings.
- Auth: mostly public or simple API keys
- Ingestion: batch and on-demand
- Transformation: transcription → diarization → summarization
- Status: working

### Phase 2 — Text feeds *(natural next step)*
RSS, newsletters, YouTube channel subscriptions, Reddit/HN threads, news aggregators.
- Auth: mostly public or simple API tokens
- Ingestion: primarily batch/scheduled
- Transformation: chunking → summarization → topic extraction
- Simpler than Phase 1 in some ways (no audio); the summarization pipeline is reusable

### Phase 3 — Personal and professional communications
Email (Gmail, Outlook), messengers (WhatsApp, Telegram, iMessage, Signal), corporate (Slack, Teams, Zoom chats and transcripts).
- Auth: OAuth2, complex token management, per-platform quirks
- Ingestion: real-time and historical
- Data sensitivity: high — this phase likely requires the strictest isolation
- Transformation: threading, participant resolution, topic/intent extraction
- This is where the relevance layer becomes essential — volume is high and noise is high

### Phase 4 — Structured and operational data
Project management (Jira, Linear, Notion, GitHub Issues), knowledge bases (Confluence, Sharepoint), health/fitness trackers, calendar.
- Auth: API keys and OAuth2, relatively stable
- Ingestion: event-driven and scheduled
- Different problem from Phases 1–3: less about digesting prose, more about situational awareness — what is due, what is blocked, what changed in your body metrics
- Transformation is lighter but the *interpretation* layer (what does this mean for me today) is heavier

---

## Core architectural challenges

### 1. The connector problem
Each source has its own API, auth model, rate limits, pagination, and schema. Building 20+ connectors from scratch is the most labour-intensive part of the platform and the least differentiated.

**Options:**
- **Build connectors** — full control, supports any source, high maintenance cost
- **Airbyte** (open source, 300+ connectors, self-hostable) — covers most common sources out of the box; own only the transformation and storage layers; does not cover niche sources (some health trackers, proprietary apps)
- **Hybrid** — Airbyte for standard sources (Gmail, Slack, Jira, etc.), custom connectors only where Airbyte has no support

Decision deferred. Evaluate Airbyte against the Phase 2 and Phase 3 source list before building anything custom.

### 2. The canonical data model *(most critical design decision)*
A unified representation of "a piece of content" regardless of source. A Slack message, a YouTube video, a Jira ticket, a health metric, and a newsletter all need to map to the same abstraction for the transformation and serving layers to work generically.

The canonical model needs to capture at minimum:
- Source identity (what system, what account)
- Content type (video, text, structured record, event, metric)
- Raw content or reference to it (blob key or inline)
- Participants / authors
- Temporal metadata (created, received, duration)
- Relationships (thread, reply-to, project, topic)
- Processing state (what transformations have been applied)

This model cannot be retrofitted cheaply once connectors and transformations are built against it. It must be designed before Phase 2 begins. ActivityStreams/ActivityPub is a useful reference even if not adopted literally.

### 3. The transformation problem
Different content types require different transformation pipelines:
- Audio/video → transcription → diarization → summarization (junctura handles this)
- Documents/text → OCR if needed → chunking → summarization → embedding
- Structured data → normalisation → aggregation → no summarization needed
- Real-time streams → different latency requirements than batch

The output must be consistently shaped regardless of path. The canonical data model defines the output schema; the transformation layer is responsible for populating it.

### 4. The relevance and importance layer
Summarization reduces volume. Importance flagging requires something more: a model of the user's current context — active projects, key relationships, stated interests, recent focus areas. Without this, importance scoring is just generic salience, which is not very useful.

This layer is architecturally distinct from transformation. It sits above it and reads from the persistent store rather than operating inline. It is also the component that makes this a *personal* assistant rather than a generic digest tool.

**This layer should not be designed into Phase 1 or 2.** It requires enough accumulated, structured data to be meaningful. Introduce it in Phase 3 or later.

---

## Phase 1: junctura infrastructure overhaul

### What is being fixed

The current pipeline uses the host filesystem as both persistence layer and inter-service data bus. All three services mount `/home/${USER}` and exchange data via files under `DATA_ROOT_PATH`. This creates:

- Tight host coupling — containers cannot run without the host mount
- No job visibility — progress is inferred from file existence
- No management interface — inspecting records requires manual filesystem navigation
- Blocked K8s migration — host mounts do not translate to orchestration
- User/UID workarounds (`/etc/passwd`, `/etc/group` mounts) that exist only because of the host mount

### Decisions

**Async backbone:** RabbitMQ stays as the inter-service message bus. Workers consume from queues as today. The new service layer enqueues jobs to RabbitMQ; it does not replace it.

**Persistence — PostgreSQL:**
- Primary store for all structured data: media records, job state, transcription content, summary content
- JSONB for the diarized transcription output (variable structure, avoid over-normalisation)
- Typed columns for metadata (status, timestamps, model config, strategy)
- K8s path: CloudNativePG or managed RDS/CloudSQL, same schema

**Persistence — blob storage:**
- Video files and audio files are large binaries that need storage outside the DB
- **Decision pending**: MinIO (S3-compatible, full object store) vs named Docker volume (simpler, no extra service, maps to PVC in K8s). The current access pattern is write-once/read-once per job, which does not obviously require an object store. MinIO becomes clearly necessary if: blobs need to be served over HTTP (e.g. download from management interface), or the same audio file is reprocessed multiple times across different runs.

**Service layer — Django:**
- **Django Ninja** for the API: FastAPI-style type hints + Pydantic schemas + auto OpenAPI docs on top of Django
- **Django Admin** for the management interface: CRUD, filtering, search, bulk actions on registered models — covers browsing records, job status, re-triggering jobs, viewing summaries without bespoke frontend work
- Enqueues to RabbitMQ on job submission; reads state and results from PostgreSQL
- Single unified service for now (internal + client-facing); split only when auth or rate limiting requirements diverge

**Redis:** Candidate for inter-service caching of heavy intermediate values (e.g. passing diarized transcription from transcriber to summarizer without a DB round-trip). Not decided. Evaluate when designing inter-service communication patterns in detail.

### Open design question: worker/DB coupling

The pipeline workers (extractor, transcriber, summarizer) are plain Python, not Django. Three options for how they interact with the DB:

1. **Workers write to DB directly** via psycopg/SQLAlchemy — requires maintaining a schema separate from Django migrations, or importing Django outside its normal context
2. **Workers use Django ORM** — pulls Django as a dependency into transcriber/summarizer images (heavy, couples pipeline workers to the service framework)
3. **Workers publish results onto a result queue** — Django service consumes the result queue and persists — keeps workers thin, clean separation, adds a result-consumer component to Django

Option 3 is the cleanest architecturally. Option 1 is pragmatic. Option 2 is not recommended.

### Data model (sketch)

```
content_items                        -- canonical record, one per ingested piece of content
  id (uuid, pk)
  source_type (enum: video | audio | text | structured)
  source_url (text)
  content_id (char(32))              -- MD5 hash of source_url, current media_id
  created_at, ingested_at (timestamptz)

jobs
  id (uuid, pk)
  content_item_id → content_items.id
  stage (enum: extract | transcribe | summarize)
  status (enum: pending | running | done | failed)
  started_at, finished_at (timestamptz)
  error (text, nullable)

blobs
  id (uuid, pk)
  content_item_id → content_items.id
  type (enum: video | audio)
  storage_key (text)                 -- volume path or MinIO object key
  size_bytes (bigint)
  created_at (timestamptz)

transcriptions
  id (uuid, pk)
  content_item_id → content_items.id
  content (jsonb)                    -- diarized conversation array
  created_at (timestamptz)

summaries
  id (uuid, pk)
  content_item_id → content_items.id
  model_name (text)
  context_size (int)
  strategy (text)                    -- simple | map_reduce | refine | map_refine
  raw_content (text)
  cleaned_content (text)
  created_at (timestamptz)
```

Note: the table is named `content_items` rather than `media` to anticipate Phase 2+ source types that are not media files.

### Impact on existing code

| Current | Replaced by |
|---|---|
| `path_utils.py` | DB client + blob storage client calls |
| File existence check for caching | `jobs` table status query |
| `TRANSCRIBER_FORCE_REDO`, `EXTRACTOR_FORCE_REDO` | Job re-submission via API |
| `run_client.sh` / `pipeline_runner.py` | HTTP POST to Django service |
| Each handler's file write | DB insert + blob put |
| `/home/${USER}` volume mount | Named volumes or MinIO |
| `/etc/passwd`, `/etc/group` mounts | Removed entirely |

### New infrastructure components

| Component | Image | Status |
|---|---|---|
| PostgreSQL | `postgres:17` | Decided |
| Django service | new image | Decided |
| MinIO | `minio/minio` | Pending decision (vs named volume) |
| Redis | `redis:7` | Candidate |

RabbitMQ stays unchanged.

---

## Agentic architecture consideration

### Proposal

Rather than a traditional service-oriented pipeline, the platform could be built agentic-native: external sources accessed via MCP, agents with discrete skills (extraction, transformation, summarization, interpretation), agent-to-agent communication via A2A, and a client-facing edge agent.

### Where this is a genuine win

**MCP for external source connectors** is the clearest win. The connector problem — the most labour-intensive part of the platform — is largely pre-solved if MCP is adopted. The community is already building MCP servers for Gmail, Slack, GitHub, Notion, and many other sources. Phase 2+ connectors could be largely free, with effort concentrated on what is actually differentiated: transformation, interpretation, and the user model. Going MCP-first for Phase 2 onwards is strongly worth considering regardless of how much of the rest of the architecture goes agentic.

**Agent-native for LLM-driven tasks** (summarization, interpretation, importance scoring, client-serving) is a natural fit. These involve reasoning, not just computation, and agent-to-agent delegation via A2A is a coherent model for orchestrating them.

**Orchestrator agent** that decides what transformations and summaries to apply to ingested content — rather than a fixed pipeline — gains meaningful value from being able to reason about the content and context.

### Where it adds overhead without benefit

**Deterministic, GPU/CPU-heavy operations** (WhisperX transcription, ffmpeg audio extraction, blob storage writes) do not benefit from agent reasoning. Wrapping them in agents adds token cost and non-determinism. They should remain pipeline workers invoked by agents, not agents themselves.

**The persistence layer does not go away.** Agents are stateless by design. PostgreSQL and blob storage are still required underneath — the agentic layer coordinates on top of them, not instead of them.

### Maturity risk

A2A is very new (Google, early 2025). MCP is more established but still evolving. Building on both protocols introduces churn risk. Worth being deliberate about which bets to take early vs. which to defer until the protocols stabilise.

### Synthesis: agent-augmented, not fully agentic-native

| Component | Approach | Rationale |
|---|---|---|
| External source connectors | MCP | Ecosystem solves the connector problem |
| Audio/video extraction, transcription | Traditional pipeline workers | Deterministic, GPU-bound, no reasoning needed |
| Summarization, interpretation, importance scoring | Agent-native | LLM tasks where reasoning adds value |
| Orchestration | Orchestrator agent | Coordinates across agents with context awareness |
| Agent-to-agent coordination | A2A | Where agents delegate; accept protocol immaturity risk selectively |
| Persistence | PostgreSQL + blob storage | Unchanged — agents need durable state too |
| Client-facing | Edge agent or API | Agent is natural for interactive use; API for programmatic access |
| Async queue for deterministic workers | RabbitMQ | Stays, for GPU-heavy async work |

The architecture is not "everything is an agent" but "agents for reasoning, services for computation, MCP for connectivity." This avoids over-agentifying deterministic work while capturing the genuine benefits of the paradigm where it applies.

### Impact on open questions

- **Connector strategy**: MCP-first largely supersedes the Airbyte option for Phase 2+. Airbyte remains relevant for sources without MCP servers and for historical bulk imports.
- **Worker/DB coupling**: unchanged — deterministic workers still need the result queue pattern or direct DB writes.
- **A2A adoption timing**: defer to Phase 2 or 3; validate MCP connectors first.

---

## Configuration and secrets management

*Implemented in PR E (`feat/config-env-split`).*

### Classification

- **Config** (`env/config.env`) — all non-secret vars: model names, context sizes, temperatures, timeouts, batch sizes, feature flags, endpoints, subcatalogue names, broker topology, polling intervals, ratios. Committed to git. Single universal file, no per-environment overlays.
- **Secrets** (`env/secrets.env`) — credentials, tokens, API keys, webhook URLs only (10 vars). Never committed plaintext. Gitignored.

### SOPS — secrets encryption

[Mozilla SOPS](https://github.com/getsops/sops/releases) encrypts values, not keys — variable names are visible in diffs. Replaces the previous GPG-symmetric approach.

**Installation (required on every machine running the stack):**
```bash
# Ubuntu/Debian
curl -LO https://github.com/getsops/sops/releases/download/v3.9.4/sops-v3.9.4.linux.amd64
sudo mv sops-v3.9.4.linux.amd64 /usr/local/bin/sops
sudo chmod +x /usr/local/bin/sops
```

**First-time setup (once per machine):**
```bash
# Generate GPG key if you don't have one
gpg --full-generate-key   # RSA 4096, no expiry

# Get fingerprint
gpg --list-secret-keys --keyid-format LONG

# Update .sops.yaml with your fingerprint (already committed — edit if deploying on a new key)
```

**Encrypt secrets (first time or after key rotation):**
```bash
sops --encrypt env/secrets.env > env/secrets.env.sops
git add env/secrets.env.sops
```

**Edit secrets:**
```bash
sops env/secrets.env.sops   # decrypts to $EDITOR, re-encrypts on save
```

### Runtime injection

`start.sh` uses `sops exec-env` to decrypt secrets into the subprocess environment — nothing written to disk:
```bash
sops exec-env env/secrets.env.sops -- bash -c 'docker compose ...'
```

Config is sourced directly (`source env/config.env`) since it contains no secrets.

Each Compose service receives only the vars it needs (least-privilege):
- Pipeline services: `env_file: env/config.env` + explicit secret pass-throughs (`BROKER_USER`, `BROKER_PW`, `GLITCHTIP_DSN`, etc.)
- Ollama: `env_file: env/config.env` only
- Grafana: `GF_SECURITY_ADMIN_USER` / `GF_SECURITY_ADMIN_PASSWORD` pass-through only
- GlitchTip: secrets available via shell interpolation (`${GLITCHTIP_DB_PASSWORD}` etc.) — no env_file needed

---

## Open questions

| Question | Options | Notes |
|---|---|---|
| Blob storage | MinIO vs named Docker volume | Decide based on whether blobs need HTTP serving or multi-run reuse |
| Worker/DB coupling | Direct psycopg vs result queue pattern | Option 3 (result queue) preferred architecturally |
| Connector strategy | MCP-first vs Airbyte vs build | MCP preferred for Phase 2+; Airbyte for sources without MCP servers and bulk historical imports |
| A2A adoption timing | Phase 2 vs Phase 3 vs defer | Validate MCP connectors first; A2A is immature |
| Canonical data model | Design needed | Must be done before Phase 2 begins |
| Personal tool vs productized | — | Affects multi-tenancy, auth complexity throughout |
| Relevance/importance layer | — | Defer to Phase 3; requires accumulated data and a user model |

---

## Out of scope

- Kubernetes migration (Phase 1 overhaul is the prerequisite)
- Phases 2–4 implementation (requirements will be refined per phase)
- Real tokenizer for summarizer — tracked in `project_future_refactors.md`
- `torch.load` workaround removal — tracked in `project_future_refactors.md`
- Monitoring/observability decoupling — tracked in `project_future_refactors.md`
