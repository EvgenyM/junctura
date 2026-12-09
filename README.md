# Junctura

**A self-hosted personal awareness platform.** Junctura connects the data
streams you rely on, correlates them, and turns them into something you can
act on: summaries today; priorities and follow-ups next. It runs on your own
hardware, so your data stays with you.

![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)
![Status: early development](https://img.shields.io/badge/status-early%20development-orange.svg)

> [!NOTE]
> **Early development.** What works today is a media pipeline: it ingests
> video and audio, transcribes it and summarizes it with local LLMs. The
> multi-source hub described below is the direction, not yet the product.
> Expect breaking changes.

![A summary in Junctura's viewer: the source, model and update time, then the summary's sections and key facts](docs/images/summary-viewer.png)

<sub>The summary viewer, showing a summary of a synthetic test conversation.</sub>

## Why

Staying informed and acting on what matters costs too much attention.
Podcasts pile up, threads go unread, and priorities are scattered across
calendars, boards and trackers. Junctura's mission is to **reduce the cost
of staying informed and acting on what matters**, without handing your data
to anyone: everything is self-hosted, and no third-party service touches the
raw data.

## Vision

1. **Connect** to any data stream: media, feeds, communications, calendars,
   project boards, issue trackers, reporting tools.
2. **Correlate** the streams with each other: the same person, project or
   deadline seen across sources.
3. **Serve** the result to assistants, prioritisation tools and reminders:
   ultimately, a personal assistant built on your own data.

The first target use case is an **Eisenhower matrix** (urgent × important)
of priorities and follow-ups, built from your calendar, boards and issues.
The full picture: [vision and requirements](docs/architecture/platform-requirements.md).

## What works today

- **Media ingestion:** any source [yt-dlp](https://github.com/yt-dlp/yt-dlp)
  supports, with audio extracted by ffmpeg.
- **Transcription and speaker diarization:** WhisperX (faster-whisper +
  pyannote) on an NVIDIA GPU.
- **Summarization with local LLMs:** vLLM, Ollama or any OpenAI-compatible
  server, with four strategies (simple, map-reduce, refine, map-refine).
- **Platform:** Django API, admin and HTML summary viewer; PostgreSQL for
  records, MinIO for media and the model cache; RabbitMQ-driven workers.
- **Operations:** Prometheus, Grafana, Loki, Alertmanager and GlitchTip;
  encrypted backups with off-host replication.
- **No-GPU development:** a local stack for the summarize path, e.g. on a
  Mac against an LLM running on the host.

## Roadmap

**Next, product:**
- A canonical data model that links items across sources
- First connectors: calendar, project boards, issue trackers
- Cross-source correlation and the Eisenhower-matrix use case
- A relevance layer, starting from explicit signals (priorities, due dates,
  project membership)

**Next, engineering:**
- CI pipeline and broader test coverage
- A maintained replacement for the MinIO images no longer on Docker Hub
- Extract and transcribe in the no-GPU stack
- Hardening before exposing the stack beyond localhost

Details: [`docs/TODO.md`](docs/TODO.md).

## Architecture at a glance

```mermaid
flowchart LR
    url([Source URL]) --> api[Django API<br/>+ viewer]
    api --> mq[(RabbitMQ)]
    mq --> ex[Extractor<br/>yt-dlp, ffmpeg]
    ex --> tr[Transcriber<br/>WhisperX]
    tr --> su[Summarizer<br/>local LLM]
    ex & tr -. media .-> minio[(MinIO)]
    ex & tr & su -- results --> api
    api --> pg[(PostgreSQL)]
```

Full topology and message flow: [services](docs/architecture/services.md) ·
schema: [data model](docs/architecture/data-model.md).

## Quick start

**Requirements:** a Linux host with an NVIDIA GPU (validated on an RTX 4090,
24 GB), Docker with the NVIDIA Container Toolkit, SOPS and a GPG key.

```bash
# in a clone of this repository
cp env/samples.env env/secrets.env      # fill in your credentials
# put your GPG fingerprint on the pgp: lines of .sops.yaml, then:
sops --encrypt --input-type dotenv env/secrets.env > env/secrets.env.sops
TRANSCRIBER_HF_HUB_OFFLINE=0 ./start.sh build   # first start: build, start, allow model downloads
```

Step by step, including cookies and the first-run model download:
[installation guide](docs/guides/installation.md). To summarize with vLLM instead
of Ollama: [configuration](docs/guides/configuration.md#llm-backend).

**No NVIDIA GPU?** `./scripts/local.sh build` runs the summarize path against
an OpenAI-compatible LLM on your machine: see the
[local dev stack](docs/guides/local-dev.md).

## Usage

```bash
./run_client.sh <url>      # extract → transcribe → summarize
```

Open `http://localhost:8000/content/<content_id>/summary/` for the rendered
summary, or `GET /api/content/<content_id>` for JSON. Re-running stages,
managing the stack and more: [usage guide](docs/guides/usage.md).

## Documentation

| | |
|---|---|
| **Guides** | [Installation](docs/guides/installation.md) · [Local dev](docs/guides/local-dev.md) · [Usage](docs/guides/usage.md) · [Configuration](docs/guides/configuration.md) · [Monitoring](docs/guides/monitoring.md) · [Backup & restore](docs/guides/backup-restore.md) |
| **Architecture** | [Vision](docs/architecture/platform-requirements.md) · [Services](docs/architecture/services.md) · [Data model](docs/architecture/data-model.md) · [Backup design](docs/architecture/backup.md) · [Launch inventory](docs/architecture/launch-inventory.md) |
| **Project** | [TODO](docs/TODO.md) · [Parked decisions](docs/parked-decisions.md) · [Gotchas](docs/operational-gotchas.md) · [Test plan](docs/test-suite-plan.md) |

Everything, indexed: [`docs/README.md`](docs/README.md).

## Contributing

Issues and pull requests are welcome; for anything larger than a fix, open
an issue first. Workflow, tests and drift gates: [`CONTRIBUTING.md`](CONTRIBUTING.md).
Security problems: please report them privately, see [`SECURITY.md`](SECURITY.md).

## License

Apache License 2.0 — see [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE).
