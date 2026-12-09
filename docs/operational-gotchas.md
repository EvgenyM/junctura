# Operational gotchas

Non-obvious failure modes that have bitten this codebase. Each entry
names the symptom you'd actually see, then the underlying cause, then how
to avoid or recover. Add new entries as you encounter them.

---

## Docker

### `docker image prune` "0 B reclaimed" is not a no-op

When `docker image prune -f` lists deletions but reports
`Total reclaimed space: 0B`, **don't** conclude nothing happened. Dangling
images often share their entire layer chain with tagged ancestors that
are still around — layer removal is reference-counted, so dropping the
dangling tag only decrements the count. The disk doesn't free until the
last reference goes.

Measure reclaim with `docker system df` *before* and *after* the full
cleanup pass, not after each step. Plan tiers: dangling first, then
named-but-superseded tags, then build cache last. The build cache holds
references to image layers, so deleting tagged image layers orphans cache
entries — `docker builder prune -f` is the second shoe.

Observed during a cleanup pass: pruning 25 dangling images reported 0 B;
follow-up `docker rmi` of named-but-superseded images dropped images from
116 GB → 66.56 GB (~49 GB freed retroactively across the two steps),
then `docker builder prune -f` freed another 42.85 GB.

### Docker bind-mounted *files* pin the inode at container start

When docker bind-mounts a single file (not a directory) into a container,
it resolves and pins the inode at container start. To update a
bind-mounted file while the container is running, write **in-place**
using shell redirect (`some-cmd > /path/to/file`) — this truncates and
rewrites the existing inode, and the container sees the new content
live.

Do NOT use `mv` — it replaces the inode at the path; the container's
mount still holds the old (now zombie, kept alive by the mount) inode.
After an in-place write, `docker restart <container>` is still advisable
to clear any stale FD cache inside the process (e.g. yt-dlp).

If the container was previously started with the host-side path missing,
docker creates a *directory* stub. A container that bind-mounts a single
*file* then refuses to start until the stub is removed and a file
restored — exactly what silently killed `junctura-extractor` for days
(`Exited (127)`, crash-looped by `restart: unless-stopped`) every time
`$XDG_RUNTIME_DIR` was cleared by a logout/reboot.

**Fixed structurally:** junctura now bind-mounts the cookies *directory*
(`$COOKIES_HOST_PATH` → `/workspace/extractors/ytdl/cookies`), not the
`.cookies` file inside it. A Docker-auto-created stub is then a harmless
empty directory mounted over a directory mount-point (container starts
normally) instead of a fatal dir-onto-file collision.

But the directory itself is still inode-pinned by any container that
already mounts it. The first cut of this fix had `start.sh` do
`rm -rf` + `mkdir` each run — a brand-new directory inode. A container
that came up *before* `start.sh` re-ran (dockerd auto-restarts it on
`systemctl restart docker`; `docker compose up -d` then won't recreate
it — unchanged spec) stayed pinned to the dead inode and saw a silently
empty cookies dir → yt-dlp ran cookieless. So the same in-place rule
that applies to bind-mounted *files* applies to this *directory*:
`start.sh` now does **`mkdir -p` (never `rm -rf`)** and truncate-writes
`.cookies` in place, preserving the directory inode. A reused or
already-running container then sees the freshly written cookies on a
plain `./start.sh` — no forced recreate. Only a stale *regular file* at
the path (the pre-dir-mount layout) is removed so `mkdir` can take its
place; it all lives under user-owned `$XDG_RUNTIME_DIR`, so no sudo is
needed *most of the time* — see the host-boot caveat below. The general
Docker rule above (file mounts pin an inode; missing source → directory
stub) is unchanged.

**Host-boot caveat — and the `start.sh` guard.** A *third* failure mode
showed up: a host reboot (or `systemctl restart docker`) restarts every
container under `restart: unless-stopped` *before* `start.sh` can run.
If the bind source is missing at that moment (`$XDG_RUNTIME_DIR` was
cleared by the boot), dockerd recreates it — owned by `root`, since
dockerd runs as root. When `start.sh` finally runs, `chmod 700
"$COOKIES_HOST_PATH"` fails with a cryptic "Operation not permitted"
and the stack is left with an empty root-owned cookies dir (extractor
runs cookieless, downloads fail silently on auth-gated content).
`start.sh` now detects this before `chmod`: if `$COOKIES_HOST_PATH`
exists but isn't owned by the current user, it prints the exact `sudo
chown -R $USER:$USER` / `sudo chmod 700` recipe and exits, instead of
failing further down with an opaque message. The fix isn't fully
autonomous (we won't sudo from the script), but a clear recipe
collapses the recovery from "stare at logs" to a copy-paste.

### docker-compose `${VAR:-}` empty string ≠ unset

In `compose-*.yml`, this:

```yaml
environment:
  - VLLM_PLUGINS=${VLLM_PLUGINS:-}
```

evaluates to `VLLM_PLUGINS=""` (empty string) when `VLLM_PLUGINS` is
unset on the host. **vLLM treats `VLLM_PLUGINS=""` as "load no
plugins"**, while `VLLM_PLUGINS` being completely unset means "load all
available plugins". Two very different behaviors.

For env vars where the application distinguishes empty-string from unset
(allowlists, plugin lists, feature flags), **do not** use
`- VAR=${VAR:-}`. Either omit the env mapping entirely, or provide a
real default that means "don't filter" for the application. Quick check
after a failed run: `docker exec <container> env | grep VAR_NAME`. If
you see `VAR_NAME=` (bare equals), you're in this trap.

Common vLLM env vars in this category: `VLLM_PLUGINS`,
`VLLM_DISABLED_PLUGINS`, anything that's a comma-separated allow/deny
list.

### Killing `docker compose build` cleanly

`pkill -f 'start.sh ... build'` only kills the bash wrapper. The
`docker compose` CLI, the `docker-compose` cli-plugin, and the
`buildx bake` child keep running — their command lines don't match that
pattern. They get re-parented to init and continue executing the build in
the docker daemon, leaving an orphan tree. A subsequent retry spawns its
own compose+buildx tree and you end up with two concurrent buildkit jobs.

To stop a build cleanly: `pkill -f 'docker compose.*build'`, or kill by
process group: `kill -- -<pgid>` where `<pgid>` is the wrapper's pgid
(`ps -o pgid= -p <pid>`). For BuildKit specifically,
`docker buildx prune -f` cancels in-flight builds (and frees cache —
pair with caution if you want to keep the wheel cache). After killing,
verify with `ps -ef | grep -E 'docker compose|buildx bake'`.

---

## Networking

### Probe dockerized services on the docker network, not host localhost

Multi-service stacks frequently bind the same in-container port (e.g.
`8000`) on multiple services. The host port mapping decides which one
your `localhost` request lands on. The other services are still
reachable on the docker network at `http://<service-name>:<port>` but
invisible from `localhost:<host-mapped-port>`.

In junctura, host port 8000 is mapped to `junctura-web` (Django); vLLM's
port 8000 is reachable only as `http://vllm:8000` on the `mqnet` docker
network. A `404` from `curl http://localhost:8000/health` looks like
vLLM is broken when in fact vLLM was healthy and serving for hours — the
404 was Django's. Hours can be lost diagnosing the wrong service.

How to probe correctly:

- `docker compose ps` or `docker port <container>` — see what the host
  sees vs. what's only on the docker network.
- `docker exec <other-svc> curl http://<target-svc>:<port>/health` —
  probe via the docker network from a sibling container.
- `docker exec <target> curl localhost:<port>/health` — probe from
  inside the target itself.
- `docker inspect <container> --format '{{.State.Health.Status}}'` and
  `--format '{{json .State.Health.Log}}'` — the source of truth for "is
  this service up?".
- READ the HTML of any 404 response — Django/Rails error pages identify
  themselves clearly.

Red-flag pattern: "service X says healthy in `docker ps` but
`curl localhost:<port>/<route>` returns weird HTML or 404." That's not
the service being broken — that's you talking to the wrong service.

### A host firewall reload silently kills all container egress

Docker installs its iptables rules (`DOCKER`, `DOCKER-FORWARD`,
`DOCKER-ISOLATION-*`, the `DOCKER-USER` jump, per-bridge `FORWARD`
accepts, and a `POSTROUTING MASQUERADE` for the bridge subnet) **once**,
at daemon start / network create. Anything that flushes netfilter
*afterwards* — a `firewalld`/`ufw` restart, a manual `iptables -F`, a
VPN client, a host firewall-management tool re-applying its policy —
wipes those rules and Docker does **not** reinstall them on its own.

Symptom (observed 2026-05-17, mid-`/smoke`): every container on the
bridge loses **all** outbound internet — DNS may still resolve (Docker's
embedded resolver is intra-bridge) but every external TCP connect times
out, across all containers and all destinations. Intra-bridge traffic
keeps working (RabbitMQ, Postgres, MinIO are fine), and **the host
itself still reaches the internet** (host traffic uses `OUTPUT`, not
`FORWARD`), so it looks like a DNS or application bug, not a network
wipe. The tell is in `iptables`:

```
sudo iptables -L FORWARD -n        # Chain FORWARD (policy DROP) + ZERO rules
sudo iptables -t nat -S | grep -i masq   # no MASQUERADE for 172.x.0.0/16
```

`FORWARD` policy `DROP` with an empty chain and no bridge `MASQUERADE`
= Docker's ruleset is gone. Fix:

```
sudo systemctl restart docker      # reinstalls the full chain set
```

then `./start.sh` to bring the stack back up cleanly. This is distinct
from the L3 intra-bridge desync in `docs/architecture/launch-inventory.md`
item 11 (which is container↔container on the bridge and is fixed by a
network recreate) — this one is bridge→WAN egress and needs the daemon
to rebuild NAT + FORWARD. Diagnose egress with raw connects from inside
a container (`python3 -c 'import socket;socket.create_connection(("1.1.1.1",443),5)'`)
to separate "no egress at all" from a site-specific or IPv6-only issue —
don't trust a single yt-dlp `[Errno 101]` to mean "IPv6 problem".

---

## yt-dlp

### YouTube's n-challenge needs a JS runtime in the extractor image

Symptom: extract fails 1–3 s after start with
`ExtractorError: [youtube] <id>: Requested format is not available`,
and `--list-formats` returns only `mhtml` storyboard rows. The
preceding log line is the smoking gun:

```
WARNING: [youtube] <id>: n challenge solving failed: Some formats may
be missing. Ensure you have a supported JavaScript runtime and
challenge solver script distribution installed.
```

Cause: YouTube embeds an "n-parameter" in each streaming URL, generated
by a JS function delivered with the player. yt-dlp's pure-Python JS
interpreter handles simple n-functions but fails on the harder ones
YouTube ships now — and the n-param has nothing to do with auth, so
fresh cookies don't help. Without a solved n-param the URL is rejected
by GVS and only the no-n-required storyboard formats survive in the
returned list. Empirically (2026-05-30) none of `player_client=ios |
android | mweb | web` get past it on Shorts; `ios`/`android` are
automatically skipped when cookies are present anyway (yt-dlp guards
against leaking auth to those clients).

Fix shipped (2026-05-30, on `chore/extractor-cookies-dir-mount`):

1. `docker/Dockerfile-media-extractor` adds `nodejs` to the apk install
   (Alpine 3.21 ships Node 22 LTS, ~50 MB layer).
2. `requirements/extractor.txt` adds `yt-dlp-ejs` — the Python package
   that ships the JS solver scripts yt-dlp runs in the runtime.
3. `queues/extractor_queue_handler.py` passes `js_runtimes={"node": {}}`
   to `YoutubeDL(...)`. yt-dlp's default-enabled runtime is `deno`,
   which we don't ship; this opts into `node`. The Python `js_runtimes`
   takes a *dict* of `{name: {config}}`, not the bare list the CLI flag
   suggests — passing a list raises
   `ValueError: Invalid js_runtimes format`.

If YouTube changes the n-challenge in a way the EJS scripts can't keep
up with, the next escalation is the
[`bgutil-ytdlp-pot-provider`](https://github.com/Brainicism/bgutil-ytdlp-pot-provider)
sidecar (PO Token route — different challenge entirely, sidesteps the
n-param). That's deferred until needed.

---

## GPU / NVML

### Laptop dGPU power-cycle breaks NVML in already-running containers

Symptom: `nvidia-smi` from the host works fine, but inside a running GPU
container it returns `Failed to initialize NVML: Unknown Error`. CUDA
dies with `no CUDA-capable device is detected`. PyTorch / pynvml /
TensorFlow all fail the same way.

This happens specifically on NVIDIA laptop GPUs (Optimus / dGPU+iGPU).
When the dGPU power-cycles — system suspend, lid close/open, aggressive
PCIe ASPM, `nvidia-persistenced` not running — `/dev/nvidia0` etc. get
re-created with new inodes/major-minors. Containers were started with
the OLD device nodes bind-mounted in, so they keep stale handles. The
host driver is healthy; only the in-container view is broken.

**Fix:** `docker restart <gpu-container>` re-runs the nvidia runtime
hook and re-injects fresh device nodes.

In junctura, **all three GPU containers are affected**:
`junctura-transcriber`, `junctura-summarizer`, and `ollama-server`. If
Ollama runs on CPU only, the symptom is a `RemoteDisconnected` error in
the summarizer (Ollama drops the connection mid-inference rather than
returning an error). Always check and restart all three.

The `/smoke` skill includes an Ollama NVML pre-flight check that
auto-restarts Ollama when NVML fails. Pre-flight check before submitting
work to GPU workers: `docker exec <gpu-container> nvidia-smi`.

Mitigations worth trying on a laptop:

- `sudo nvidia-smi -pm 1` to enable persistence mode (keeps the driver
  loaded under no-load).
- Run `nvidia-persistenced` as a systemd unit
  (`sudo systemctl enable --now nvidia-persistenced`).
- Add a healthcheck that runs `nvidia-smi` so the container
  self-restarts when the GPU is lost. Junctura's GPU containers don't
  currently have GPU-aware healthchecks — worth adding.

Distinguish from the toolkit-not-installed bug: if BOTH host and
container `nvidia-smi` fail, it's the toolkit; if only the container
fails, it's the power-cycle.

### TurboQuant CUSTOM attention backend on Ampere — provisional

⚠️ **Provisional finding, needs re-verification.** The original
observation used `curl localhost:8000/health` from the host, but port
8000 is host-mapped to **Django (junctura-web), not vllm**. The 404 was
Django's. EngineCore being in `S (sleeping)` on `run_busy_loop` waiting
on `queue.get` is normal post-init idle, not a deadlock. Re-test by
hitting vllm from within the docker network
(`docker exec junctura-vllm curl localhost:8000/v1/models`) before
relying on this finding.

Original (possibly incorrect) report: the `turboquant_vllm` plugin
(`tq4_backend`) registers a `CUSTOM` attention backend that's selected
via `--attention-backend CUSTOM`. On the prior 4090 (Ada Lovelace, SM
8.9) this worked fine for `QuantTrio/Qwen3.5-9B-AWQ` at 65k context. On
the A5000 Laptop (Ampere, SM 8.6) it appeared to load model weights
into VRAM successfully (10.9 GB used, confirmed) and then deadlock
silently — GPU util at 0%, EngineCore in S (sleeping), API never bound,
no error surfaced. Suspected reason: TurboQuant's CUSTOM kernel has an
Ada-only fast path with a missing/broken Ampere fallback (FP8 native
ops, 4th-gen tensor cores etc. are SM 8.9+).

If the finding holds after re-verification: on Ampere or older GPUs (SM
≤ 8.6), do not pass `--attention-backend CUSTOM` in `VLLM_EXTRA_ARGS` —
use the FlashAttention 2 default. AWQ weight quantization still works
via the Marlin kernel.

---

## Caches

### tiktoken cache defaults to `/tmp/data-gym-cache`

tiktoken's `read_file_cached()` resolves the cache directory in this
order:

1. `$TIKTOKEN_CACHE_DIR` — if set
2. `$DATA_GYM_CACHE_DIR` — legacy alias
3. `tempfile.gettempdir() + "/data-gym-cache"` — default, resolves to
   `/tmp/data-gym-cache` in a container

Mounting a Docker named volume at `/root/.cache/tiktoken` silently does
nothing without `TIKTOKEN_CACHE_DIR` set — tiktoken never looks there.
The container appears to work (loads from `/tmp/data-gym-cache` in the
writable layer), but the cache is lost on container recreate.

Junctura sets `TIKTOKEN_CACHE_DIR=/root/.cache/tiktoken` in
`compose-dev.yml` under `media-summarizer.environment`. Pre-warm with:

```bash
docker exec junctura-summarizer /workspace/venv-summarize/bin/python3 -c \
  "import tiktoken; [tiktoken.get_encoding(e) for e in ['gpt2','cl100k_base','p50k_base','r50k_base']]"
```

### Model loaders write to multiple cache directories

The transcriber stack uses three model families and two cache
directories:

| Library | Cache path |
|---|---|
| WhisperX (faster-whisper, ctranslate2) | `~/.cache/huggingface/` |
| pyannote (`Inference.from_pretrained`) | `~/.cache/torch/pyannote/` |
| WhisperX align model (`download.pytorch.org`) | `~/.cache/torch/hub/checkpoints/` |

Both `~/.cache/huggingface/` and `~/.cache/torch/` need to be in
`model_cache_targets` (in `queues/transcriber_queue_handler.py`) AND
mounted as named volumes in `compose-dev.yml`. The L3 backup-restore
test caught a coverage gap when only the HF path was registered (~410
MB of torch.hub re-downloads on every disaster recovery).

**Generalizable rule:** any new model loader = audit which cache
directory it writes to, register it in `model_cache_targets` AND add a
named volume covering that path.

### `huggingface_hub` makes API revision checks on every `from_pretrained`

Even with all model bytes cached locally, `huggingface_hub` contacts
`huggingface.co` on every `from_pretrained()` to verify the local cache
is current. The check is small and the library falls back to the local
cache if the API is unreachable, so it doesn't break offline operation —
but strict packet-count = 0 air-gap testing will fail without an
explicit opt-out.

Measured 2026-05-09 during the post-restore smoke that closed the
bulk-download coverage gap (PR #19): ~192 KiB total payload over ~6 TCP
connections to `huggingface.co` (CloudFront, TLS SNI confirmed) during
the 87s smoke window. Two clusters: WhisperX/faster-whisper init and
pyannote diarization init. No `Downloading:` lines in worker logs. No
bulk transfer — max segment 1448 B, ~165 KiB upper-bound for unique
payload across all connections.

**Why we use the env-var path, not the kwarg.** Per-call opt-out via
`local_files_only=True` only works on `whisperx.load_model` (signature
exposes the kwarg, propagates to `faster_whisper.WhisperModel`).
`whisperx.load_align_model(language_code, device, model_name=None,
model_dir=None)` doesn't expose the kwarg — it calls
`Wav2Vec2Processor.from_pretrained(..., cache_dir=model_dir)` and
`Wav2Vec2ForCTC.from_pretrained(...)` directly without forwarding
`local_files_only`. `DiarizationPipeline` is the same shape — its
`__init__` accepts only `use_auth_token` and the model config; it
calls `Pipeline.from_pretrained(model_config, use_auth_token=...)`
without a `local_files_only` knob. So the only universal lever is the
env var.

**Shipped:** `HF_HUB_OFFLINE=1` and `HF_HUB_DISABLE_TELEMETRY=1` are
set on the transcriber service in `compose-dev.yml`. The first
disables both the revision check and any download attempt; the second
is a defence-in-depth knob that kills analytics pings (already
covered by `HF_HUB_OFFLINE` in practice, but cheap insurance).

**Cold-cold-install workaround.** If both the named volume
(`hf-cache-transcriber`) and the MinIO bucket (`junctura-models`) are
empty — e.g. on a fresh disaster-recovery start before any seeding
— the worker fails on first model load with `LocalEntryNotFoundError`
("Cannot find an appropriate cached snapshot folder … outgoing traffic
has been disabled"). Recovery: `TRANSCRIBER_HF_HUB_OFFLINE=0 ./start.sh`
(recreates only the transcriber with downloads allowed), run a smoke
(which warms L1; the post-job hook pushes to MinIO), then a plain
`./start.sh` puts it back offline. No rebuild needed — it's an env
change. From PR #19's bootstrap step onwards, L2 is always seeded
before a fresh container boot, so this only matters on a first-ever
stack bring-up — or after anything that renames the volumes and the
bucket: the cephmind → junctura rename hit it on 2026-12-09 (fresh
`junctura_*` volumes, empty `junctura-models`).

---

## L3 backup-restore validation

The full procedure for validating L3 (cold-start → snapshot-restore →
smoke with HF egress = 0) lives in `.claude/commands/l3-validate.md`
and is invokable as `/l3-validate`. The lessons below are durable
knowledge that needs to outlive any specific revision of the skill.

### Real age keypair, not placeholders

`BACKUP_AGE_RECIPIENT` in `env/config.env` and `BACKUP_AGE_IDENTITY` in
`env/secrets.env.sops` shipped with placeholder values until commit
`559c526`. Anything older silently fails at the `age` step. Generate
with `docker run --rm --entrypoint age-keygen junctura-backup:latest`
(the host doesn't need `age` installed; the image bundles it).

### `.sops.yaml` regex must match the encrypted filename

Default project rule was `env/secrets\.env$` which never matched the
actual `env/secrets.env.sops`, so any `sops` edit failed with
"error loading config: no matching creation rules found". Fixed in
`559c526` to `env/secrets\.env\.sops$`.

### Editing dotenv-format SOPS files needs explicit type flags

`sops set` and the bare `sops <file>` editor mode infer JSON for `.sops`
files and fail with `Error unmarshalling input json`. Working
incantation:
`EDITOR=<sed-script> sops --input-type dotenv --output-type dotenv env/secrets.env.sops`.

### `COOKIES_HOST_PATH` must be exported for any compose run against `compose-dev.yml`

The compose file interpolates `COOKIES_HOST_PATH` on every invocation,
including from `./scripts/backup.sh`. Workaround when not running
through `start.sh`: prepend
`COOKIES_HOST_PATH="${XDG_RUNTIME_DIR:-/tmp}/junctura-cookies"`. The
cookies file just needs to exist at that path; a prior `./start.sh up`
populates it.

### Sudo cannot be automated from Claude

Caching `sudo -v` in the user's tty doesn't help; the Bash tool's
subshell has a different tty. Either run sudo commands in the user's
terminal (recommended for tcpdump) or use the `!` prefix at the Claude
prompt for one-shots that don't need a password. The `!` prefix
subshell is also not a real tty for password prompts.

### HF DNS quirk for tcpdump filter

`huggingface.co` and `cas-bridge.xethub.hf.co` resolve from this host;
`cdn-lfs.huggingface.co` and `xet.huggingface.co` do not (HF migrated
to xet, the old subdomains are dead). tcpdump fails at filter compile
if any host doesn't resolve. The two that DO resolve cover both the API
surface and the actual model-blob CDN.

### Worker restart is required AFTER restore

`model_cache pull` runs once at container start. Workers that came up
against an empty MinIO need a `docker restart` to re-execute the pull
against now-populated MinIO. Forgetting this falsifies the test —
workers fall back to huggingface.co downloads on first job. The skill's
step 7 enforces this.

### RabbitMQ consumer ack timeout vs cold-cache downloads

RabbitMQ's default consumer ack timeout is 30 min. A cold wav2vec2
download alone is ~50 min @ 130 KB/s from `download.pytorch.org`. When
a transcribe job triggers a from-scratch download, the channel is
killed before `_publish_next` completes. The except path runs,
`_publish_next` raises 406 PRECONDITION_FAILED, then `finally`'s
`basic_ack` raises `ChannelWrongStateError` → worker crashes →
restarts.

Only manifests when both the named volume AND the MinIO prefix are
empty (brand-new install, or before initial seeding completes). Once
L1 + L2 are warm, transcribe runtime is short and never hits 30 min.
The installation guide (`docs/guides/installation.md`) documents the
user-visible workaround (re-run the same job; the
second attempt completes in under a minute and seeds MinIO via the
post-job hook).

A real fix would extend `consumer_timeout` via
`RABBITMQ_SERVER_ADDITIONAL_ERL_ARGS=-rabbit consumer_timeout 7200000`
or move heavy loaders to the container-start phase.

---

## Smoke pipeline

### Watch pipeline logs via Loki, not per-container `docker logs`

During `/smoke` and `/l3-validate` polling, monitor container logs via
Loki's HTTP API throughout the polling loop. Cross-container visibility
in one place — when transcriber is downloading models, summarizer is
failing on tiktoken, or Ollama is silently running on CPU,
`docker logs <one-container>` misses the full picture.

```bash
curl -sG "http://localhost:3100/loki/api/v1/query_range" \
  --data-urlencode 'query={container=~"junctura-(extractor|transcriber|summarizer|vllm)"}' \
  --data-urlencode "start=$(date -d '30 seconds ago' +%s%N)" \
  --data-urlencode "end=$(date +%s%N)" \
  --data-urlencode "limit=50" \
  --data-urlencode "direction=forward"
```

Parse with Python (not jq). Use `json.loads(s, strict=False)` —
`query_range` returns valid JSON whose log values can contain raw
`\x01`/`\x1b` bytes that break `json.loads` strict mode and jq.

### `start.sh` signature

`./start.sh ollama build` does not work — it errors with
`Usage: ./start.sh [vllm] [up|restart|build|down]`. Ollama is the
default backend and takes no flag; only `vllm` is an explicit
positional:

- Ollama + rebuild: `./start.sh build`
- Ollama + up: `./start.sh up` (or just `./start.sh`)
- vLLM + rebuild: `./start.sh vllm build`

The script does `if [[ "${1:-}" == "vllm" ]]; then shift; fi` —
anything else in `$1` falls through to the `case` block as the action,
and `ollama` hits the default `*` arm with the usage error.

### Grafana crash-loops when you add a `uid:` to an already-provisioned datasource

Adding an explicit `uid:` to a datasource in
`monitoring/grafana/provisioning/datasources/datasources.yml` that was
previously provisioned *without* one makes Grafana crash-loop on the
next restart:

```
level=error msg="Failed to provision data sources" error="Datasource provisioning error: data source not found"
... starting module provisioning: ... failure: Datasource provisioning error: data source not found
```

Provisioning resolves an existing datasource by `uid`, not by name. The
new uid isn't in Grafana's DB yet, so the lookup misses and the
provisioning service fails its startup state — `restart: unless-stopped`
then loops it forever. The fix is a `deleteDatasources:` block naming
the datasource so the stale by-name row is dropped before re-creation
with the pinned uid (no-op on a fresh Grafana). **Only list datasources
you are also pinning a uid for** — deleting one with no explicit `uid:`
(e.g. Prometheus) recreates it with a fresh random uid and breaks every
dashboard that hardcodes the old one (the Prometheus dashboards pin
`PBFA97CFB590B2093`).

## Network exposure

### Host firewalls don't filter Docker-published ports

Docker inserts its own iptables rules ahead of ufw / firewalld, so a port
published on `0.0.0.0` is reachable from the network even when ufw denies
it. The control that works is the bind address: `PUBLISH_ADDRESS`
(`env/config.env`, default `127.0.0.1`), or rules in the `DOCKER-USER`
chain.

### The RabbitMQ image accepts `guest` from the network

The official `rabbitmq` image disables RabbitMQ's loopback-only rule for
`guest`. With no `RABBITMQ_DEFAULT_USER`, the full stack's broker ran
with `guest` / `guest`, administrator, reachable by anything that could
reach port 5672 / 15672. The broker now takes `BROKER_USER` /
`BROKER_PW` (falling back to `guest` only when they are unset).
Verified 2026-12-06: with a custom user, `guest` gets HTTP 401 from
another container.

### GlitchTip with sign-up closed still lets the first account register

`ENABLE_USER_REGISTRATION: "false"` refuses sign-ups (HTTP 403) once any
account exists, but a fresh instance still accepts the first one, which
is how `glitchtip-bootstrap` creates its account. Verified 2026-12-06
against `glitchtip/glitchtip` (latest): fresh bootstrap, re-run and a
refused second sign-up. The first account is not a Django superuser,
with sign-up open or closed; it owns the org the bootstrap creates.

## Local (no-GPU) dev stack

### Compose validates `depends_on` for services you don't start

`docker compose up -d <subset>` still validates the whole merged
project. Starting only the summarize path from `compose-dev.yml`
without `docker-compose.monitoring.yml` fails before anything starts:

```
service "media-extractor" depends on undefined service "glitchtip-bootstrap": invalid compose project
```

`glitchtip-bootstrap` lives in the monitoring file, and every worker
plus `junctura-web` depends on it. An overlay that drops a compose file
must trim `depends_on` (`!override`) for **every** service that names a
missing one — started or not. `compose-local.yml` does this, and
redeclares the `glitchtip_dsn` volume for the same reason.

### `host.docker.internal` reaches host servers bound to 127.0.0.1

On Docker Desktop (macOS), a container can reach a host process
listening only on `127.0.0.1` (e.g. oMLX on `127.0.0.1:18000`) at
`http://host.docker.internal:<port>` — no need to rebind the server to
`0.0.0.0`. Verified 2026-12-06 with a throwaway `curlimages/curl`
container (got the server's 401, i.e. reachable). This is Docker
Desktop behaviour; on a Linux host, `host.docker.internal` needs
`extra_hosts: ["host.docker.internal:host-gateway"]` and the server
bound to an address the bridge can reach.

### `.gitignore` `ENV/` swallowed `env/` on macOS

The Python `.gitignore` template's `ENV/` line matches the repo's
`env/` directory on a case-insensitive filesystem (macOS default,
`core.ignorecase=true`). Tracked files were unaffected, but any *new*
file under `env/` was silently ignored — `git status` simply didn't
show `env/local.env.example`. Removed 2026-12-06; secrets stay covered
by the explicit `env/secrets.env` / `env/local.env` entries. Check with
`git check-ignore -v <path>` when a new file "isn't there".

## Testing

### Stale `.pyc` when a file is rewritten within the same second at the same size

Python's bytecode cache is invalidated by the source's size **and
whole-second mtime**. Swapping a file for a same-length variant and
back within one second (e.g. a quick mutation check: `"-created_at"` →
`"-updated_at"` — both 11 characters — then restore) leaves the
`__pycache__` entry from the mutant looking valid, and the next test
run executes the mutant against the restored source. Symptom: a test
that should pass fails with the mutant's behaviour although the file on
disk is correct. Delete the module's `__pycache__/*.pyc` (or run with
`PYTHONDONTWRITEBYTECODE=1`) after any scripted swap-and-restore.
