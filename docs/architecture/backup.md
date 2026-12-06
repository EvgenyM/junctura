# Backup & restore

Backup of the live junctura stack: PostgreSQL (metadata, transcriptions,
summaries, jobs) plus MinIO (source video, extracted audio). Designed to
work in three execution contexts from a single container image: the host
shell today, CI runners shortly, and Kubernetes when the stack moves off
Compose.

---

## Prerequisites

Backup/restore reuses the project's existing host requirements — nothing
new to install:

| Tool     | Purpose                              | Where it runs                    |
| -------- | ------------------------------------ | -------------------------------- |
| Docker   | Build + run the backup container     | Host (already required)          |
| SOPS     | Decrypt `env/secrets.env.sops`       | Host (already required)          |
| GPG      | SOPS uses it to unlock the data key  | Host (already required)          |
| age      | Snapshot encryption                  | **Bundled in container**         |
| pg_dump / pg_restore | DB dump and restore      | **Bundled in container**         |
| mc       | MinIO sync                           | **Bundled in container**         |
| rsync    | NAS replication                      | **Bundled in container**         |
| awscli   | S3 replication                       | **Bundled in container**         |
| jq       | manifest.json generation             | **Bundled in container**         |

The container is `junctura-backup:latest`, built from
`docker/Dockerfile-backup` against `postgres:17-bookworm` so `pg_dump` and
`pg_restore` versions match the server.

---

## What gets backed up

| Component       | How                                          | Notes                                  |
| --------------- | -------------------------------------------- | -------------------------------------- |
| PostgreSQL      | `pg_dump -Fc --no-owner --no-acl`            | Always full; logical dump              |
| MinIO buckets   | `mc mirror --overwrite --remove`             | Incremental — only changed objects     |
| Manifest        | `manifest.json` written next to dump         | Timestamp, pg version, sizes, buckets  |

What is **not** backed up:
- RabbitMQ state (transient — re-derivable by restarting workers).
- Container/host filesystems other than the data volumes.
- WAL stream / point-in-time recovery (see "Future work").
- Application config or secrets — those live in `env/` and SOPS already.

---

## Storage layout

```
$BACKUP_DIR/
├── working/                          # mutable, fast incremental sync target
│   ├── postgres/junctura.dump        # always full
│   ├── minio/junctura-sources/       # mc mirror — only deltas transfer
│   ├── minio/junctura-audio/
│   └── manifest.json                 # last-sync metadata
└── snapshots/                        # immutable, encrypted point-in-time
    ├── junctura-20260420T120000Z.tar.zst.age
    ├── junctura-20260421T120000Z.tar.zst.age
    └── ...
```

`working/` and `snapshots/` are deliberately separate so terabyte-scale
deployments can sync often (cheap delta transfer) but snapshot less often
(full encrypted archive).

---

## Sync vs snapshot vs replicate

| Subcommand            | What it does                                 | When to run                    |
| --------------------- | -------------------------------------------- | ------------------------------ |
| `sync`                | Refresh `working/` from live stack           | Frequently (cron / on demand)  |
| `snapshot`            | Encrypt + archive `working/` to `snapshots/` | Daily / weekly                 |
| `restore <snapshot>`  | Decrypt + apply to live stack                | Disaster recovery              |
| `replicate rsync`     | Push `working/` to NAS                       | After `sync`, off-host copy    |
| `replicate s3`        | Push `working/` to S3                        | After `sync`, off-host copy    |
| `ls`                  | List local snapshots                         | Anytime                        |

`snapshot` does **not** auto-trigger `sync` — you control whether you want
the freshest possible state in the archive or the last-synced state.

---

## Configuration

### Environment variables

All knobs live in the same `env/config.env` (committed) and `env/secrets.env`
(SOPS-encrypted) the rest of the stack uses.

| Variable                  | File                  | Required for          | Default / Notes                              |
| ------------------------- | --------------------- | --------------------- | -------------------------------------------- |
| `BACKUP_DIR`              | `env/config.env`      | all                   | `~/junctura-backups`; mounted at `/backup`   |
| `BACKUP_RETAIN`           | `env/config.env`      | `snapshot`            | `7`; how many newest snapshots to keep (`0` = unlimited) |
| `BACKUP_AGE_RECIPIENT`    | `env/config.env`      | `snapshot`            | age public key (committed)                   |
| `BACKUP_AGE_IDENTITY`     | `env/secrets.env`     | `restore`             | age private key (encrypted via SOPS)         |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` | `env/secrets.env` | `sync`, `restore` | reused from main stack                  |
| `MINIO_ROOT_USER` / `MINIO_ROOT_PASSWORD` | `env/secrets.env` | `sync`, `restore` | reused from main stack          |
| `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` / `AWS_REGION` | shell or `env/secrets.env` | `replicate s3` | passed through if set |

### One-time encryption setup

Snapshots are encrypted with [age](https://github.com/FiloSottile/age) — the
same primitive SOPS uses internally, but standalone so the backup CLI works
in CI without GPG-agent.

```bash
# 1. Build the image (required for age-keygen below)
./scripts/backup.sh build

# 2. Generate a key pair (container-bundled — no host install needed)
docker run --rm --entrypoint age-keygen junctura-backup:latest > backup-age.key
chmod 600 backup-age.key   # treat like any other root credential

# 3. Put the public key in env/config.env
grep '^# public key:' backup-age.key
# Copy the age1... value into BACKUP_AGE_RECIPIENT

# 4. Put the private key in env/secrets.env, then re-encrypt
grep '^AGE-SECRET-KEY' backup-age.key
# Add as BACKUP_AGE_IDENTITY='AGE-SECRET-KEY-1...' (single-quoted)
sops --encrypt env/secrets.env > env/secrets.env.sops

# 5. Stash backup-age.key off this machine (1Password, encrypted USB, etc.)
#    so you can recover from BOTH a host loss AND a SOPS key loss.
```

Pipeline order is `tar | zstd | age`: compress before encrypt. Encrypted
bytes are incompressible, so reversing the order would leak the gain.

`restore` requires `BACKUP_AGE_IDENTITY`; `sync` and `snapshot` don't.

### Replication credentials

`replicate s3` and `replicate rsync` are off by default — they only run
when you invoke them. Configure credentials when you're ready to use them.

**S3** — credentials passed via standard AWS env vars on your shell before
running the wrapper:
```bash
export AWS_ACCESS_KEY_ID=...
export AWS_SECRET_ACCESS_KEY=...
export AWS_REGION=us-east-1
./scripts/backup.sh replicate s3 s3://my-bucket/junctura/
```
Or stash them in `env/secrets.env` (re-encrypt afterward) — the Compose
service passes them through if set.

**rsync over SSH** — needs your SSH key inside the container. The path of
least resistance is to add an `--ssh-agent` mount when you actually use
rsync replication; for one-off use, a thinner option is to invoke `docker
run` directly with `-v "$SSH_AUTH_SOCK:/ssh-agent" -e SSH_AUTH_SOCK=/ssh-agent`
and call `junctura-backup replicate rsync ...`. The wrapper doesn't bake
this in because most users won't enable rsync replication.

---

## Restore semantics

`restore` is **state-replacing**, not merging:

- PostgreSQL: `pg_restore --clean --if-exists` drops then recreates objects.
  Rows added after the snapshot are gone.
- MinIO: `mc mirror --overwrite --remove` rewrites every object in the
  snapshot and deletes any object in the live bucket that isn't in the
  snapshot. The `--overwrite` is intentional — it ensures objects modified
  in place after the snapshot revert to the snapshotted bytes — but it does
  mean restore re-transfers the full bucket contents, not just the delta.
  Plan restore time accordingly (≈ bucket size / network bandwidth).

After restore, MinIO matches the snapshot exactly — including deletion of
objects added between the snapshot time and restore time. If you want a
non-destructive merge instead, restore into a scratch deployment first and
copy what you need by hand.

### MinIO bucket versioning

Both data buckets are created with versioning enabled (see
`compose-dev.yml` → `minio-init`). This gives you object-level point-in-time
recovery inside MinIO independent of snapshots — useful for "I deleted one
file by accident, don't want to roll back the whole stack." Versioning
storage cost grows with churn; if it becomes an issue, configure a
lifecycle rule to expire non-current versions.

---

## Three execution contexts

The same `junctura-backup:latest` image runs in all three.

### Host (today)

```bash
./scripts/backup.sh sync
./scripts/backup.sh snapshot
./scripts/backup.sh restore /backup/snapshots/junctura-20260420T120000Z.tar.zst.age
./scripts/backup.sh replicate rsync user@nas:/srv/junctura-backups/
./scripts/backup.sh replicate s3 s3://my-bucket/junctura/
```

The wrapper sources `env/config.env`, decrypts secrets via SOPS into the
process environment (never to disk), then `docker compose --profile backup
run --rm junctura-backup ...`.

Build the image first with `./scripts/backup.sh build` (or any other
subcommand will trigger Compose to build on first run).

### CI / one-shot (near-term)

```bash
docker run --rm \
  --network junctura_mqnet \
  --env-file <(sops --decrypt env/secrets.env.sops) \
  --env-file env/config.env \
  -v "$BACKUP_DIR:/backup" \
  ghcr.io/<org>/junctura-backup:latest snapshot
```

The Docker network is `junctura_mqnet` (Compose prefixes the project name
to the network defined as `mqnet` in `compose-dev.yml`). No Compose
dependency. Push the image to a registry as part of your CI workflow —
that's the only piece this PR doesn't ship.

### Kubernetes (future)

The image becomes:
- A `CronJob` running `sync && snapshot && replicate s3 ...` on schedule.
- A `Job` for restore.
- A `PersistentVolumeClaim` mounted at `/backup` for `working/` and
  `snapshots/`.
- A `Secret` for `BACKUP_AGE_IDENTITY` and Postgres/MinIO credentials.

No container changes required — only orchestration glue.

---

## Operational notes

- **File ownership.** The container runs as root, so files under
  `$BACKUP_DIR/` (working dir, snapshots) are owned by `root:root` on the
  host. Cleanup with `sudo rm -rf` or via a throwaway container, e.g.
  `docker run --rm -v "$BACKUP_DIR:/x" alpine rm -rf /x/working`.
- **`mc mirror` output is chatty.** The `--quiet` flag silences progress
  bars but not per-file lines. Pipe to `tail` if running interactively.
- **First-run image build.** `./scripts/backup.sh build` builds the image
  explicitly. Any other subcommand will trigger Compose to build on first
  invocation — slower the first time.
- **GPG passphrase.** The wrapper uses SOPS, which uses GPG. If
  `gpg-agent` doesn't have your passphrase cached, you'll get prompted
  via `pinentry`. Run from a terminal (not a non-TTY context) the first
  time, or pre-warm with `sops --decrypt env/secrets.env.sops > /dev/null`.

---

## Verified

End-to-end round-trip exercised on the dev stack:

1. `sync` — full transfer (12.6 GiB across two buckets, ~2s on local
   network) plus repeat sync confirming zero-byte incremental.
2. `snapshot` — produced an encrypted ~12 GiB `.tar.zst.age` archive.
3. Marker injection — added one row to `content_items` and one object to
   `junctura-sources` after the snapshot.
4. `restore` — both markers gone post-restore. Row count and bucket
   listings matched the pre-snapshot state exactly.

---

## Future work

- **PITR / WAL archiving** for PostgreSQL once the metadata DB grows
  beyond comfortable full-dump territory. Candidate: `pgBackRest` or a
  WAL-archiving sidecar to S3.
- **Image registry push** — currently `junctura-backup:latest` is built
  locally. Add to CI when the registry is available.
- **Scheduled invocation** — no cron / CronJob ships in this PR. Add when
  you decide cadence. For interactive use, `./scripts/backup.sh` is enough.
- **Restore confirmation prompt** — currently `restore` is unconditionally
  destructive. Add `--yes`/interactive guard if you find yourself running
  it ad-hoc.
- **End-to-end restore test in CI** — spin up an ephemeral stack, restore
  a known snapshot, assert table row counts and bucket object counts.
