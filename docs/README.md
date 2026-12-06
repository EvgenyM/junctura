# Junctura documentation

Start with the [project README](../README.md) for what Junctura is and where
it stands. This index covers everything else.

## Guides — how to do things

| Guide | Covers |
|---|---|
| [Installation](guides/installation.md) | Full stack on an NVIDIA GPU host: prerequisites, SOPS/GPG secrets, cookies, first start |
| [Local dev stack](guides/local-dev.md) | The summarize path without an NVIDIA GPU, against an OpenAI-compatible LLM on your machine |
| [Usage](guides/usage.md) | Submit content, view summaries, re-run stages, start and stop the stack |
| [Configuration](guides/configuration.md) | Config files, LLM backend and GPU profiles, secrets management, sizing |
| [Monitoring](guides/monitoring.md) | Prometheus, Grafana, Loki, Alertmanager, GlitchTip: dashboards, metrics, alerts |
| [Backup & restore](guides/backup-restore.md) | Encrypted snapshots, off-host replication, object-level recovery |
| [Legacy migration](guides/legacy-migration.md) | Importing pre-PR-3 filesystem data into Postgres + MinIO |

## Architecture — how it works

| Doc | Covers |
|---|---|
| [Vision and requirements](architecture/platform-requirements.md) | Mission, phases, core design challenges, direction updates |
| [Services](architecture/services.md) | Service topology (generated) and message flow |
| [Data model](architecture/data-model.md) | Django schema ERD (generated) |
| [Backup design](architecture/backup.md) | Backup/restore architecture, env reference, operational notes |
| [Launch inventory](architecture/launch-inventory.md) | Everything `start.sh` consumes at boot; the pre-launch audit |
| [MinIO model registry](minio-model-registry.md) | Design plan for caching model weights in MinIO and restoring them |

## Project notes

| Doc | Covers |
|---|---|
| [TODO](TODO.md) | Open follow-ups and known issues |
| [Security policy](../SECURITY.md) | How to report vulnerabilities; deployment model and known gaps |
| [Parked decisions](parked-decisions.md) | Directions considered and deferred, with reasons |
| [Operational gotchas](operational-gotchas.md) | Lessons learned running the stack |
| [Test-suite plan](test-suite-plan.md) | What is tested, what is parked, and why |
| [Summarization experiments](summarization-experiments.md) | Strategy and model comparisons on a long podcast |
| [PR 3: workers to Postgres + MinIO](pr3-workers-to-pg-minio.md) | Design record of the storage migration |

Contributing workflow and drift gates: [`CONTRIBUTING.md`](../CONTRIBUTING.md).
