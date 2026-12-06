# Contributing to Junctura

Thanks for your interest. Junctura is in early development: interfaces,
schemas and layout still change. Issues and pull requests are welcome; for
anything larger than a fix, open an issue first so we can agree on the
direction. The issue forms and the pull-request template ask for what a
review needs.

**How changes land.** This repository is a published snapshot of the
development repository, refreshed as a single commit at a time. Pull
requests are reviewed here as usual; an accepted one is applied in the
development repository rather than merged on GitHub, and the PR is closed
with a link to the snapshot commit that contains it.

**Security problems** go through private reporting, not issues: see
[`SECURITY.md`](SECURITY.md).

## Development setup

**Unit tests** live under `tests/` and run against in-memory sqlite: no
stack, GPU or secrets needed. Use Python 3.12 (the web image's version):

```bash
python3 -m venv venv-test                       # one-time
venv-test/bin/pip install -r requirements/test.txt
venv-test/bin/pytest -q                         # must be green before a push
```

What is covered and what is parked: [`docs/test-suite-plan.md`](docs/test-suite-plan.md).

**Running the stack:** the [installation guide](docs/guides/installation.md)
covers the full stack on an NVIDIA GPU host. Without one, the
[local dev stack](docs/guides/local-dev.md) runs the summarize path against
an OpenAI-compatible LLM on your machine, with a smoke test.

**Git hooks** are versioned in `.githooks/`; activate them once per clone:

```bash
git config core.hooksPath .githooks
```

`pre-commit` runs the drift gates below; `pre-merge-commit` runs the unit
tests before a merge commit lands on `main`.

## Workflow

1. **Branch** for every change; never commit to `main` directly.
2. **Tests before push.** All unit tests pass. Changes that touch the
   pipeline also run the related end-to-end check: `/smoke short` (or
   `/smoke long` for chunking and long-context work), defined in
   `.claude/commands/smoke.md`. Model-registry and backup changes run
   `/l3-validate`. Docs-only changes skip e2e.
3. **Docs travel with code.** Review `README.md`, `docs/guides/*` and
   `docs/architecture/*` in the same change and update what it affects.
4. **Tests and the test plan stay in sync**: adding, changing or removing
   tests updates `docs/test-suite-plan.md` in the same commit.

The full working agreements, written for both humans and Claude Code, are
in [`CLAUDE.md`](CLAUDE.md).

## Generated docs and drift gates

Three docs are generated from code and must not drift. The pre-commit hook
runs each check when its sources are staged.

| Doc | Source | Regenerate | Check |
|---|---|---|---|
| [Data-model ERD](docs/architecture/data-model.md) | `web/core/models.py` | `./scripts/render_erd.sh` | `--check` (needs the stack up) |
| [Service topology](docs/architecture/services.md) + SVG | the three compose files | `./scripts/render_arch.sh` | `--check` |
| [Launch inventory](docs/architecture/launch-inventory.md) | `start.sh`, `.sops.yaml`, compose files | `python3 scripts/render_launch_inventory.py` | `--check` |

**Why the topology SVG is committed:** GitHub's Mermaid renderer doesn't
load the ELK layout engine, and the 28-node graph collapses into an
unreadable strip. `scripts/render_arch.py` emits Mermaid from the compose
files; `scripts/render_arch.sh` renders it with the pinned
`minlag/mermaid-cli` Docker image (Mermaid + headless Chromium + ELK), so no
Node toolchain is needed. The first run pulls the image (~500 MB, 2–3 min);
`docker pull minlag/mermaid-cli:11.12.0` once to avoid the wait mid-commit.

**The launch inventory** is also the pre-launch audit: run its checklist
top to bottom before every `./start.sh up | restart | build`.

## Where things go

| What | Where |
|---|---|
| Deferred follow-ups | [`docs/TODO.md`](docs/TODO.md) |
| Plans and parked decisions | [`docs/parked-decisions.md`](docs/parked-decisions.md) |
| Operational gotchas, lessons learned | [`docs/operational-gotchas.md`](docs/operational-gotchas.md) |
| Architecture and requirements | [`docs/architecture/`](docs/architecture/) |
| Project-specific Claude Code skills | `.claude/commands/` |

## License

By contributing you agree that your contributions are licensed under the
[Apache License 2.0](LICENSE).
