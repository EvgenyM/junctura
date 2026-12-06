# Services topology and message flow

Service-level architecture of junctura. The **Service topology** SVG
embedded below (between the `ARCH_AUTOGEN_*` markers) is auto-generated
from the union of `compose-dev.yml` + `compose-vllm.yml` +
`docker-compose.monitoring.yml`:

1. `scripts/render_arch.py` shells out to `docker compose config
   --format json --profile <each>` and emits a Mermaid `flowchart TD`
   block.
2. `scripts/render_arch.sh` pipes that block through `minlag/mermaid-cli`
   (a Docker image bundling Mermaid + headless Chromium + the ELK
   layout engine) to produce `services.svg`, which is committed to the
   repo.

Both artifacts are drift-checked by the pre-commit hook (any of the
three compose files staged → `render_arch.sh --check`). We ship the
pre-rendered SVG because GitHub's Mermaid bundle doesn't load ELK,
and dagre's auto-layout produces a wide-narrow strip on a 28-node
diagram. The SVG bypasses GitHub's renderer entirely.

Both LLM backends (Ollama and vLLM) appear in the topology because the
diagram shows the architectural surface, not the running mode at any
given moment. `./start.sh` selects between them at runtime.

The **Message flow** section at the bottom is hand-authored Mermaid
(small enough that GitHub's dagre handles it fine). It captures the
dynamic pipeline (extract → transcribe → summarize) that doesn't fall
out of the compose file. Update it when queue routing keys, MinIO
bucket usage, or the worker↔web API contract change.

## Service topology

<!-- ARCH_AUTOGEN_START -->
<p align="center">
  <img src="services.svg" alt="junctura service topology" />
</p>

> Run `python3 scripts/render_arch.py` to print the Mermaid source
> (e.g. for copying into <https://mermaid.live>). The SVG above is
> pre-rendered with the ELK layout engine, which GitHub's Mermaid
> bundle doesn't load — so we ship the rendered output.
<!-- ARCH_AUTOGEN_END -->

### Legend

**Shapes**
- cylinder — data store (Postgres / MinIO / Redis)
- rectangle — application service
- horizontal-line subroutine box — named Docker volume
- dashed border — profile-gated service (`profiles:` set; not in the
  default stack — only `junctura-backup` today)

**Label annotations**
- `[gpu]` — service requests an NVIDIA GPU
- `:port` — public host port mapping (one or more)

**Edges**
- solid arrow — `depends_on` (compose-declared startup ordering)
- dotted arrow — runtime "uses" relationship that compose doesn't
  declare. Curated in `scripts/render_arch.py`'s `_RUNTIME_USES` map
  (only entry today: summarizer → ollama; ollama is reachable at
  runtime via `OLLAMA_ENDPOINT` but isn't a startup dependency
  because Ollama doesn't expose a healthcheck)
- solid line, no arrowhead — named-volume mount

**Why no per-edge `healthy`/`started` labels?** Architecture diagrams
should answer "what depends on what", not "what condition is the
dependency on" — the latter is a startup-orchestration detail.

**Grouping.** Services are bucketed into themed subgraphs (core
pipeline / data plane / LLM backends / metrics & logs / error
tracking) by a curated map in `scripts/render_arch.py`
(`_SERVICE_GROUPS`). The grouping is editorial — not derivable from
compose — and a service not yet classified shows up in an "other"
subgraph at the bottom until someone adds it to the map. Each
subgraph uses Mermaid's `direction TB` so dagre stacks members
vertically; the SVG render uses ELK for tighter clusters than dagre.

## Message flow

A four-stage chain over a single RabbitMQ topic exchange
(`topic_media_processor`), with `junctura-web` as the system of record
(Postgres + MinIO buckets) and the workers as message consumers. Each
worker chains to the next stage itself by publishing under the next
stage's routing key; the final `results` message is consumed by
`junctura-web`'s `consume_results` management command, which flips
`ContentItem.processing_status` and emits the in-app notification.

```mermaid
sequenceDiagram
    participant U as User
    participant W as junctura-web
    participant Q as RabbitMQ
    participant E as junctura-extractor
    participant T as junctura-transcriber
    participant S as junctura-summarizer
    participant L as Ollama / vLLM
    participant M as MinIO

    U->>W: POST /api/content (URL)
    W->>Q: publish (extractor routing key)
    Q->>E: deliver
    E->>M: store source (junctura-sources)
    E-->>W: PATCH /api/jobs/{id} (per-stage status)
    E->>Q: publish (transcriber routing key)
    Q->>T: deliver
    T->>M: read source, store audio (junctura-audio)
    T-->>W: PATCH job + write Transcription rows
    T->>Q: publish (summarizer routing key)
    Q->>S: deliver
    S->>L: prompt + receive summary
    S-->>W: PATCH job + write Summary row
    S->>Q: publish (results routing key)
    Q->>W: consume_results flips ContentItem.processing_status
    U->>W: GET /api/content/{id} (final state)
```

### Sidecar: model-cache layer (PR #19)

Disjoint from the per-job message flow. Each GPU worker pulls its model
caches from MinIO at container start and pushes any newly-downloaded
files back after each successful job (single-flight to avoid
concurrent-job upload churn). The encrypted backup snapshot covers the
`junctura-models` bucket so a full disaster-recovery restore yields a
warm registry without re-downloading from huggingface.co.

```mermaid
flowchart LR
    subgraph workers["GPU workers"]
        T["junctura-transcriber<br/>(~/.cache/huggingface, ~/.cache/torch)"]
        S["junctura-summarizer<br/>(~/.cache/tiktoken)"]
    end
    M[("MinIO<br/>junctura-models")]
    subgraph upstream["upstream cold-install sources"]
        HF[("huggingface.co")]
        PT[("download.pytorch.org")]
        TT[("openaipublic<br/>(tiktoken)")]
    end
    SNAP[("junctura-backup<br/>encrypted snapshot")]

    T -- "boot: pull" --> M
    S -- "boot: pull" --> M
    T -- "post-job: push (single-flight)" --> M
    S -- "post-job: push (single-flight)" --> M
    HF -. "WhisperX, pyannote" .-> T
    PT -. "wav2vec2" .-> T
    TT -. "encoding tables" .-> S
    M -- "mc mirror --remove" --> SNAP
```
