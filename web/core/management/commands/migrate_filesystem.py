"""
Filesystem migration — one-time migration of existing data into PostgreSQL + MinIO.
Idempotent: safe to run multiple times.
"""
import os
import re
import mimetypes
from pathlib import Path

import orjson
from django.conf import settings
from django.core.management.base import BaseCommand
from minio import Minio

from core.models import (
    Source, SourceKind, ContentItem, ContentType, ProcessingStatus,
    Blob, BlobType, Transcription, Summary,
)

SUMMARY_PATTERN = re.compile(
    r"^(?P<content_id>[a-f0-9]{32})"
    r"(?:_(?P<model>.+?)_ctx(?P<ctx>\d+)(?:_(?P<strategy>[a-z_]+?))?)?"
    r"(?P<raw>_raw)?"
    r"\.html$"
)


class Command(BaseCommand):
    help = "Migrate existing filesystem data to PostgreSQL + MinIO"

    def add_arguments(self, parser):
        parser.add_argument(
            "--data-root",
            default=os.environ.get("DATA_ROOT_PATH", ""),
            help="Root data directory (defaults to DATA_ROOT_PATH env var)",
        )
        parser.add_argument(
            "--dry-run", action="store_true",
            help="Report what would be done without making changes",
        )
        parser.add_argument(
            "--skip-minio", action="store_true",
            help="Skip MinIO upload (DB records only)",
        )

    def handle(self, *args, **options):
        data_root = Path(os.path.expanduser(options["data_root"]))
        self.dry_run = options["dry_run"]
        self.skip_minio = options["skip_minio"]

        if not data_root.exists():
            self.stderr.write(f"Data root does not exist: {data_root}")
            return

        if not self.dry_run and not self.skip_minio:
            endpoint = settings.MINIO_ENDPOINT.replace("http://", "").replace("https://", "")
            self.minio_client = Minio(
                endpoint,
                access_key=settings.MINIO_ACCESS_KEY,
                secret_key=settings.MINIO_SECRET_KEY,
                secure=settings.MINIO_ENDPOINT.startswith("https"),
            )
        else:
            self.minio_client = None

        # Create legacy source
        if not self.dry_run:
            self.legacy_source, _ = Source.objects.get_or_create(
                name="Legacy Filesystem",
                source_kind=SourceKind.CUSTOM,
                defaults={"uri": str(data_root), "is_active": False},
            )
        else:
            self.legacy_source = None

        # Discover content IDs
        content_ids = self._discover_content_ids(data_root)
        self.stdout.write(f"Found {len(content_ids)} unique content IDs")

        if self.dry_run:
            for cid in sorted(content_ids):
                self.stdout.write(f"  {cid}")
            self.stdout.write("Dry run complete — no changes made.")
            return

        # Create ContentItem records
        for cid in sorted(content_ids):
            ContentItem.objects.get_or_create(
                content_id=cid,
                defaults={
                    "source": self.legacy_source,
                    "content_type": ContentType.VIDEO,
                    "processing_status": ProcessingStatus.COMPLETED,
                },
            )

        # Migrate each data type
        self._migrate_blobs(data_root / "sources", BlobType.SOURCE_VIDEO, settings.MINIO_BUCKET_SOURCES)
        self._migrate_blobs(data_root / "audio", BlobType.EXTRACTED_AUDIO, settings.MINIO_BUCKET_AUDIO)
        self._migrate_transcriptions(data_root / "text")
        self._migrate_summaries(data_root / "summaries")

        self.stdout.write(self.style.SUCCESS("Migration complete."))

    def _discover_content_ids(self, data_root: Path) -> set:
        content_ids = set()
        for subdir in ["audio", "sources", "text"]:
            d = data_root / subdir
            if not d.exists():
                continue
            for f in d.iterdir():
                if not f.is_file():
                    continue
                stem = f.stem
                # Content IDs are 32-char hex strings
                cid = stem[:32]
                if len(cid) == 32 and all(c in "0123456789abcdef" for c in cid):
                    content_ids.add(cid)
        return content_ids

    def _migrate_blobs(self, directory: Path, blob_type: str, bucket: str):
        if not directory.exists():
            self.stdout.write(f"  Skipping {directory} (not found)")
            return

        count = 0
        for f in directory.iterdir():
            if not f.is_file():
                continue
            cid = f.stem[:32]
            if len(cid) != 32 or not all(c in "0123456789abcdef" for c in cid):
                continue

            try:
                item = ContentItem.objects.get(content_id=cid)
            except ContentItem.DoesNotExist:
                continue

            storage_key = f"{cid}/{f.name}"
            blob, created = Blob.objects.get_or_create(
                content_item=item,
                blob_type=blob_type,
                defaults={
                    "bucket": bucket,
                    "storage_key": storage_key,
                    "size_bytes": f.stat().st_size,
                    "content_type": mimetypes.guess_type(f.name)[0] or "",
                },
            )

            if created and self.minio_client:
                self.minio_client.fput_object(bucket, storage_key, str(f))
                self.stdout.write(f"  Uploaded {f.name} → {bucket}/{storage_key}")

            count += 1

        self.stdout.write(f"  {blob_type}: {count} files processed")

    def _migrate_transcriptions(self, directory: Path):
        if not directory.exists():
            self.stdout.write("  Skipping transcriptions (not found)")
            return

        count = 0
        for f in directory.glob("*.json"):
            cid = f.stem[:32]
            if len(cid) != 32 or not all(c in "0123456789abcdef" for c in cid):
                continue

            try:
                item = ContentItem.objects.get(content_id=cid)
            except ContentItem.DoesNotExist:
                continue

            if Transcription.objects.filter(content_item=item).exists():
                continue

            with open(f, "rb") as fh:
                content = orjson.loads(fh.read())

            speakers = {turn.get("speaker", "Unknown") for turn in content}
            Transcription.objects.create(
                content_item=item,
                content=content,
                speaker_count=len(speakers),
                segment_count=len(content),
            )
            count += 1

        self.stdout.write(f"  Transcriptions: {count} imported")

    def _migrate_summaries(self, directory: Path):
        if not directory.exists():
            self.stdout.write("  Skipping summaries (not found)")
            return

        # Collect all summary files, group by base key (without _raw)
        file_groups = {}  # base_key -> {raw: path, cleaned: path}
        for f in directory.glob("*.html"):
            match = SUMMARY_PATTERN.match(f.name)
            if not match:
                self.stdout.write(f"  Skipping unparseable: {f.name}")
                continue

            cid = match.group("content_id")
            model = match.group("model") or ""
            ctx = match.group("ctx") or ""
            strategy = match.group("strategy") or ""
            is_raw = bool(match.group("raw"))

            base_key = f"{cid}_{model}_{ctx}_{strategy}"
            if base_key not in file_groups:
                file_groups[base_key] = {"raw": None, "cleaned": None, "meta": {
                    "content_id": cid, "model": model,
                    "ctx": int(ctx) if ctx else None, "strategy": strategy,
                }}
            if is_raw:
                file_groups[base_key]["raw"] = f
            else:
                file_groups[base_key]["cleaned"] = f

        count = 0
        for base_key, group in file_groups.items():
            meta = group["meta"]
            cid = meta["content_id"]

            try:
                item = ContentItem.objects.get(content_id=cid)
            except ContentItem.DoesNotExist:
                continue

            raw_content = ""
            cleaned_content = ""
            if group["raw"]:
                raw_content = group["raw"].read_text(errors="replace")
            if group["cleaned"]:
                cleaned_content = group["cleaned"].read_text(errors="replace")

            # Skip if we only have neither
            if not raw_content and not cleaned_content:
                continue

            # Check for existing
            existing = Summary.objects.filter(
                content_item=item,
                model_name=meta["model"],
                context_size=meta["ctx"],
                strategy=meta["strategy"],
            ).exists()
            if existing:
                continue

            Summary.objects.create(
                content_item=item,
                model_name=meta["model"],
                context_size=meta["ctx"],
                strategy=meta["strategy"],
                raw_content=raw_content,
                cleaned_content=cleaned_content,
            )
            count += 1

        self.stdout.write(f"  Summaries: {count} imported")
