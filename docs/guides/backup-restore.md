# Backup & restore

PostgreSQL + MinIO backup runs in a dedicated `junctura-backup` container behind
the `backup` Compose profile. Same image works on the host today, in CI
tomorrow, and as a K8s `CronJob` later — see
[`docs/architecture/backup.md`](../architecture/backup.md) for the full design,
prerequisites, env-var reference, and operational notes.

## Host prerequisites

Nothing new. You already have everything from the [installation guide](installation.md):
**Docker** (build + run the container), **SOPS + GPG** (decrypt secrets).
`age`, `pg_dump`, `pg_restore`, `mc`, `rsync`, `aws` and `jq` are all bundled
inside the `junctura-backup` image.

## One-time configuration

```bash
# 1. Build the backup image
./scripts/backup.sh build

# 2. Generate an age key pair (container-bundled — no host install needed)
docker run --rm --entrypoint age-keygen junctura-backup:latest > backup-age.key
chmod 600 backup-age.key

# 3. Copy the public key (age1...) into env/config.env as BACKUP_AGE_RECIPIENT
grep '^# public key:' backup-age.key

# 4. Copy the private key (AGE-SECRET-KEY-...) into env/secrets.env as
#    BACKUP_AGE_IDENTITY, single-quoted, then re-encrypt:
grep '^AGE-SECRET-KEY' backup-age.key
sops --encrypt env/secrets.env > env/secrets.env.sops

# 5. Stash backup-age.key off-host (1Password, encrypted USB, etc.) so a host
#    loss doesn't take the decryption key with it.
```

Optional knobs in `env/config.env`:
- `BACKUP_DIR` — where backups live on the host (default `~/junctura-backups`)
- `BACKUP_RETAIN` — how many snapshots to keep (default `7`, `0` = unlimited)

## Day-to-day commands

```bash
./scripts/backup.sh sync             # refresh working/ from live stack (incremental)
./scripts/backup.sh snapshot         # encrypt + archive working/ → snapshots/
./scripts/backup.sh ls               # list snapshots with sizes
./scripts/backup.sh restore /backup/snapshots/junctura-<UTC>.tar.zst.age
```

`sync` is read-only against the live stack and re-runnable. `snapshot`
operates on the last `sync`'d state, so the typical flow is `sync && snapshot`.
`restore` is **destructive** — it `pg_restore --clean`s the database and
`mc mirror --remove`s the buckets so they match the snapshot exactly,
including deleting objects added after the snapshot was taken.

Snapshots live under `$BACKUP_DIR/snapshots/` and are owned by `root` on the
host (the container runs as root). Use `sudo rm` or a throwaway container to
clean them up.

## Off-host replication (optional)

Both replication targets are off by default and need credentials configured
on first use.

**S3** — set AWS env vars on your shell (or in `env/secrets.env`):
```bash
export AWS_ACCESS_KEY_ID=...
export AWS_SECRET_ACCESS_KEY=...
export AWS_REGION=us-east-1
./scripts/backup.sh replicate s3 s3://my-bucket/junctura/
```

**rsync to NAS** — needs SSH credentials inside the container; see
[`docs/architecture/backup.md`](../architecture/backup.md) for the
SSH-agent mount pattern.
```bash
./scripts/backup.sh replicate rsync user@nas:/srv/junctura-backups/
```

## Object-level recovery (without a full restore)

The MinIO buckets have versioning enabled. If you only need to recover one
deleted/overwritten file, query its versions via `mc ls --versions
local/junctura-sources/<key>` and copy the version you want — no snapshot
required.
