"""
One-time migration: move flat-path audio blobs to foldered layout.

Before: junctura-audio/{content_id}.mkv
After:  junctura-audio/{content_id}/{content_id}.mkv

Finds flat-path objects in the audio bucket, matches each to its Blob row,
copies to the foldered key, updates Blob.storage_key, then deletes the
original. Orphans (flat objects with no Blob row) are logged and skipped —
destructive cleanup is a separate call.

Usage:
  docker exec junctura-web python manage.py migrate_audio_keys --dry-run
  docker exec junctura-web python manage.py migrate_audio_keys
"""
from django.conf import settings
from django.core.management.base import BaseCommand
from minio import Minio
from minio.commonconfig import CopySource

from core.models import Blob, BlobType


class Command(BaseCommand):
    help = "Migrate flat-path audio blobs ({cid}.mkv) to foldered ({cid}/{cid}.mkv)"

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        dry_run = options["dry_run"]

        endpoint = settings.MINIO_ENDPOINT.replace("http://", "").replace("https://", "")
        client = Minio(
            endpoint,
            access_key=settings.MINIO_ACCESS_KEY,
            secret_key=settings.MINIO_SECRET_KEY,
            secure=settings.MINIO_ENDPOINT.startswith("https"),
        )
        bucket = settings.MINIO_BUCKET_AUDIO

        flat_keys = [
            o.object_name
            for o in client.list_objects(bucket, recursive=False)
            if not o.is_dir and "/" not in o.object_name
        ]

        blob_by_key = {
            b.storage_key: b
            for b in Blob.objects.select_related("content_item").filter(
                blob_type=BlobType.EXTRACTED_AUDIO,
            )
        }

        migrated = 0
        orphaned = 0
        for key in flat_keys:
            blob = blob_by_key.get(key)
            if blob is None:
                self.stdout.write(self.style.WARNING(
                    f"  [ORPHAN] {bucket}/{key} — no Blob row, skipping"
                ))
                orphaned += 1
                continue

            cid = blob.content_item.content_id
            new_key = f"{cid}/{cid}.mkv"
            prefix = "[DRY-MV]" if dry_run else "[MV]"
            self.stdout.write(f"  {prefix} {bucket}/{key} → {bucket}/{new_key}")
            if not dry_run:
                client.copy_object(bucket, new_key, CopySource(bucket, key))
                blob.storage_key = new_key
                blob.save(update_fields=["storage_key"])
                client.remove_object(bucket, key)
            migrated += 1

        verb = "Would migrate" if dry_run else "Migrated"
        self.stdout.write(self.style.SUCCESS(
            f"{verb}: {migrated}, orphan skipped: {orphaned}"
        ))
