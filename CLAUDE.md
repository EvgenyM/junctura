# Claude Code — project guide

Orientation for anyone (human or agent) working on junctura with Claude Code.
Project-wide README is `README.md`; this file covers only the bits that shape
how Claude should operate here.

## `.claude/` — local vs shared

Two files live side by side and are treated very differently:

| File | Scope | Git |
|---|---|---|
| `.claude/settings.local.json` | your machine only | **gitignored** |
| `.claude/settings.json` | the project | **committed** |

Same split applies to `.claude/agents/`, `.claude/commands/`, `.claude/hooks/`
— anything in those directories is shared.

**Workflow when you discover something useful:**

1. Iterate locally — a permission you keep allowing, a hook that keeps
   helping, a slash command you find yourself typing — lives in
   `settings.local.json` first.
2. If it would help a teammate too, move the entry into `settings.json`
   (or the appropriate `agents/` / `commands/` / `hooks/` file) and commit.
3. Keep credentials out of both. `settings.local.json` lives on disk in
   plaintext; if a permission entry needs a password, fetch it from `sops`
   or a shell alias instead of inlining it.

## Working agreements

Rules that apply to **every** code change in this repo, no exceptions without
explicit override:

1. **Always branch.** Never commit directly to `main` for any kind of change —
   features, fixes, refactors, config tweaks, dependency bumps, anything. Branch
   *before* making changes when possible (saves a stash dance later).
2. **No commits without approval.** Show the diff, propose a message, wait for
   the go. Don't run `git commit` autonomously even on a feature branch.
3. **No `git push` until tests pass.** Two gates:
   - **Unit tests: all must pass.** Run the project's unit-test suite
     (when one exists — see "Test coverage status" below) and require
     a fully-green run before pushing.
   - **E2E tests: related ones must pass.** Run only the e2e tests the
     change could plausibly affect. The two e2e skills today are
     `/smoke` (full extract → transcribe → summarize pipeline; URLs
     pinned in `.claude/commands/smoke.md` — `/smoke short` for routine
     pre-push, `/smoke long` for chunking / long-context changes) and
     `/l3-validate` (MinIO model registry destructive backup-restore
     cycle, for changes to `model_cache_targets`, the backup pipeline,
     or worker entrypoint cache wiring). If a change is in a layer no
     e2e test covers (e.g. docs-only, `.githooks/*`, render scripts),
     surface that and skip — don't run an unrelated test for ritual.

   **Test coverage status:** unit tests run via `venv-test/bin/pytest -q`
   (configured in `pytest.ini`; deps in `requirements/test.txt`). The
   first wave covers `content_id`, `path_utils`,
   `constants`/`JobStage` alignment, `_resolve_content_id`, and one
   Django happy-path view; `Summary.updated_at` freshness (upsert,
   API ordering, summary viewer, migration backfill) and the summary
   reading page followed — see
   `docs/test-suite-plan.md`. Expansion is incremental.
4. **Docs travel with code.** Every commit reviews `CLAUDE.md`, `README.md`,
   `docs/guides/*`, `docs/architecture/*`, and product/requirements files
   for changes the commit implies, and updates what's affected in the same
   commit. A commit
   that *should* touch docs but doesn't is incomplete. The obligation is
   the *review*: a commit that genuinely needs no doc touch (typo fix,
   internal config tweak with no user-facing surface) still passes.
5. **Project plans + skills live in the repo, not in user-global Claude
   paths.** Work plans, design decisions, parked architectural directions,
   deferred follow-ups, and project-specific slash-command skills go under
   `docs/` or `.claude/commands/` respectively — never under `~/.claude/...`.
   Cross-session behavioural memory still lives in the user memory system;
   the test is "would a teammate benefit from seeing this?" — if yes,
   repo. Canonical homes:
   - Plans / parked decisions → `docs/parked-decisions.md`
   - Operational gotchas / lessons learned → `docs/operational-gotchas.md`
   - Deferred follow-ups → `docs/TODO.md`
   - Architecture / requirements → `docs/architecture/*`
   - Project-specific skills → `.claude/commands/`
6. **Test plan and tests stay in sync.** Every commit that adds,
   changes, or removes tests updates `docs/test-suite-plan.md` in
   the same commit. Conversely, every change to the plan that names
   a new test target either lands the test or moves the entry into
   the deferred list with a one-line reason. The plan is the
   canonical record of what we've chosen to test and what we've
   parked — it must not drift from the code.

The recent PR cadence — small reviewed branches merged via GitHub PR within
roughly a week — follows from these rules.

## Canonical references

- `README.md` — project overview: mission, vision, status, roadmap, quick
  start. Keep it short; technical detail belongs in the guides.
- `docs/README.md` — index of all docs. How-to guides (installation,
  local dev, usage, configuration, monitoring, backup) live in
  `docs/guides/`; contributor workflow and drift gates in `CONTRIBUTING.md`.
- `docs/architecture/data-model.md` — Django schema ERD (auto-generated;
  run `./scripts/render_erd.sh` after any `web/core/models.py` change).
- `docs/architecture/services.md` + `docs/architecture/services.svg` —
  service topology + message flow. The SVG is auto-generated from the
  union of `compose-dev.yml`, `compose-vllm.yml`, and
  `docker-compose.monitoring.yml`: `scripts/render_arch.py` emits a
  Mermaid block, `scripts/render_arch.sh` pipes it through the
  `minlag/mermaid-cli` Docker image (Mermaid + headless Chromium +
  ELK) to produce the committed SVG. We ship pre-rendered because
  GitHub's Mermaid bundle doesn't load ELK and dagre flattens dense
  graphs into a strip. Run `./scripts/render_arch.sh` after any
  compose change. Message-flow section is hand-authored Mermaid.
- `docs/architecture/launch-inventory.md` — what `start.sh` consumes
  at boot: compose includes, plaintext config, encrypted secrets,
  cookies decryption, exported host-side env vars. Hand-authored
  audit checklist on top + auto-generated table block (parsed from
  `start.sh` + `.sops.yaml`) in the middle. **Read top-to-bottom
  before every launch** — this is the canonical pre-launch audit.
- `docs/architecture/overhaul-requirements.md`,
  `docs/architecture/platform-requirements.md` — product direction.
- `env/config.env` — all non-secret knobs, with inline comments.
- `env/samples.env` — the secrets template. Real values live in
  `env/secrets.env.sops` (encrypted) — decrypt with `sops`.

## Day-to-day commands

```bash
./start.sh vllm                  # bring the stack up (vLLM backend)
./start.sh vllm build            # rebuild images + up
./run_client.sh <url>            # submit content through the pipeline
./scripts/render_erd.sh          # regenerate the data-model ERD
./scripts/render_erd.sh --check  # CI-style drift gate (exits 1 on stale)
./scripts/render_arch.sh         # regenerate services.md + services.svg
./scripts/render_arch.sh --check # drift gate for both
python3 scripts/render_launch_inventory.py         # regenerate launch-inventory.md
python3 scripts/render_launch_inventory.py --check # drift gate
venv-test/bin/pytest -q          # run the unit-test suite
./scripts/local.sh build         # no-NVIDIA dev stack: summarize path vs a host LLM (docs/guides/local-dev.md)
python3 scripts/local_smoke_summarize.py  # local summarize smoke — NOT a /smoke substitute
```


## One-time setup per clone

```bash
git config core.hooksPath .githooks   # activate versioned pre-commit hooks
```

The `pre-commit` hook has three drift gates, each fired only when its
sources are staged:

- `render_erd.sh --check` when `web/core/models.py` is staged.
- `render_arch.sh --check` when any of `compose-dev.yml` /
  `compose-vllm.yml` / `docker-compose.monitoring.yml` is staged.
- `python3 scripts/render_launch_inventory.py --check` when any of
  `start.sh` / `.sops.yaml` / the three compose files / the renderer
  itself is staged.

Auto-generated docs can't drift from their sources.

The `pre-merge-commit` hook guards `main`: before a merge commit lands
there (`git merge --no-ff`; fast-forwards skip hooks) it runs the unit
tests and stops the merge if they fail.

## Conventions worth knowing

- **Secrets via SOPS.** Commit `env/secrets.env.sops`, never
  `env/secrets.env`. `sops env/secrets.env.sops` opens an in-place editor.
- **Force-redo is an API concern**, not an env flag — see
  `docs/guides/usage.md` ("Re-running a pipeline stage").
- **Content ID** is `md5(source_url)`. Shared module `content_id.py` at
  the repo root is imported by both the Django service and the workers
  (workers don't import Django). Baked into each image via Dockerfile
  COPYs — touch the function and both sides move together.
