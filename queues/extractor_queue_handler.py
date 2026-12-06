"""
Extractor worker:
  1. download source media via yt-dlp to tmpfs-backed /tmp
  2. upload source to MinIO (junctura-sources/{content_id}/<filename>)
  3. extract audio (ffmpeg -> Matroska) to /tmp/{content_id}.mkv
  4. upload audio to MinIO (junctura-audio/{content_id}/{content_id}.mkv)
  5. POST blob records to Django API
  6. hand off to transcriber queue with {content_id, audio_blob_key, ...}

`/tmp` is tmpfs in Compose (size=12G), so downloads live in RAM and are
wiped at container exit. We still delete explicitly in `finally` — tight
loops with 3h videos would otherwise evict cache aggressively.
"""
from __future__ import annotations

import mimetypes
import os
import shutil
import time
from pathlib import Path
from typing import Optional

import ffmpeg
import sentry_sdk
from yt_dlp import YoutubeDL

from constants import (
    PARAM_EXTRACTOR_QUEUE,
    PARAM_TRANSCRIBER_QUEUE,
    STAGE_EXTRACT,
    TASK_AUDIO_BLOB_KEY,
    TASK_AUDIO_BUCKET,
    TASK_CONTENT_ID,
    TASK_SOURCE_URL,
)
from queue_handler import QueueHandler
from queues.metrics import (
    audio_extraction_duration_seconds,
    download_duration_seconds,
    media_file_size_bytes,
)
from queues.minio_client import MinioClient
from queues.schemas import BlobRecord

from glitchtip_dsn import resolve_glitchtip_dsn

if dsn := resolve_glitchtip_dsn():
    sentry_sdk.init(dsn=dsn, traces_sample_rate=1.0)


TMP_DIR = Path(os.environ.get("EXTRACTOR_TMP_DIR", "/tmp"))
MINIO_BUCKET_SOURCES = os.environ.get("MINIO_BUCKET_SOURCES", "junctura-sources")
MINIO_BUCKET_AUDIO = os.environ.get("MINIO_BUCKET_AUDIO", "junctura-audio")
EXTRACTOR_FORMAT_SELECTOR = os.environ.get(
    "EXTRACTOR_FORMAT_SELECTOR",
    "bestvideo[height<=1080]+bestaudio/best[height<=1080]",
)
EXTRACTOR_COOKIE_FILE = os.environ.get(
    "EXTRACTOR_COOKIE_FILE",
    "./extractors/ytdl/cookies/.cookies",
)
DISK_HEADROOM_MULTIPLIER = float(os.environ.get("EXTRACTOR_DISK_HEADROOM", "1.5"))


class ExtractorQueueHandler(QueueHandler):

    stage = STAGE_EXTRACT
    next_routing_key = PARAM_TRANSCRIBER_QUEUE

    def __init__(self):
        super().__init__(
            queue_name=PARAM_EXTRACTOR_QUEUE,
            routing_key=PARAM_EXTRACTOR_QUEUE,
        )
        self.minio = MinioClient()

    # ── Main ───────────────────────────────────────────────────────────────

    def process(self, task_info: dict) -> dict:
        content_id: str = task_info[TASK_CONTENT_ID]
        source_url: str = (
            task_info.get(TASK_SOURCE_URL) or task_info.get("message_media_url")
        )
        if not source_url:
            raise ValueError(f"No source_url in task_info for {content_id}")

        source_path: Optional[Path] = None
        work_dir: Path = TMP_DIR / content_id
        work_dir.mkdir(parents=True, exist_ok=True)
        audio_path: Path = TMP_DIR / f"{content_id}.mkv"

        try:
            self._ensure_disk_headroom(source_url)

            t0 = time.perf_counter()
            source_path = self._download(source_url, content_id, work_dir)
            download_duration_seconds.labels(queue=self.queue_name).observe(
                time.perf_counter() - t0
            )

            try:
                media_file_size_bytes.labels(
                    queue=self.queue_name, media_type="video",
                ).observe(source_path.stat().st_size)
            except OSError:
                pass

            t0 = time.perf_counter()
            self._extract_audio(source_path, audio_path)
            audio_extraction_duration_seconds.labels(queue=self.queue_name).observe(
                time.perf_counter() - t0
            )

            try:
                media_file_size_bytes.labels(
                    queue=self.queue_name, media_type="audio",
                ).observe(audio_path.stat().st_size)
            except OSError:
                pass

            source_key = f"{content_id}/{source_path.name}"
            source_size = self.minio.fput(
                MINIO_BUCKET_SOURCES,
                source_key,
                str(source_path),
                content_type=mimetypes.guess_type(source_path.name)[0] or "",
            )

            audio_key = f"{content_id}/{content_id}.mkv"
            audio_size = self.minio.fput(
                MINIO_BUCKET_AUDIO,
                audio_key,
                str(audio_path),
                content_type="audio/x-matroska",
            )

            source_mime = mimetypes.guess_type(source_path.name)[0] or ""
            self.api.post_blobs(content_id, [
                BlobRecord(
                    blob_type="source_video",
                    bucket=MINIO_BUCKET_SOURCES,
                    storage_key=source_key,
                    size_bytes=source_size,
                    content_type=source_mime,
                ),
                BlobRecord(
                    blob_type="extracted_audio",
                    bucket=MINIO_BUCKET_AUDIO,
                    storage_key=audio_key,
                    size_bytes=audio_size,
                    content_type="audio/x-matroska",
                ),
            ])

            return {
                TASK_CONTENT_ID: content_id,
                TASK_SOURCE_URL: source_url,
                TASK_AUDIO_BUCKET: MINIO_BUCKET_AUDIO,
                TASK_AUDIO_BLOB_KEY: audio_key,
            }
        finally:
            if audio_path.exists():
                try:
                    audio_path.unlink()
                except OSError:
                    pass
            if work_dir.exists():
                shutil.rmtree(work_dir, ignore_errors=True)

    # ── Pre-flight & yt-dlp ────────────────────────────────────────────────

    def _ensure_disk_headroom(self, url: str) -> None:
        """
        Query yt-dlp for filesize_approx and fail fast if tmpfs can't hold
        it. Prevents the classic "downloaded 7 GB of a 10 GB video, no
        room for audio extraction" lockup.
        """
        try:
            with YoutubeDL({"quiet": True, "noplaylist": True, "simulate": True}) as ydl:
                info = ydl.extract_info(url, download=False)
        except Exception as e:
            print(f"[EXTRACTOR] filesize probe failed (non-fatal): {e}")
            return

        approx = info.get("filesize_approx") or info.get("filesize") or 0
        if not approx:
            return
        free = shutil.disk_usage(str(TMP_DIR)).free
        required = int(approx * DISK_HEADROOM_MULTIPLIER)
        if free < required:
            raise RuntimeError(
                f"Insufficient /tmp space: need ~{required / 1e9:.1f} GB "
                f"(filesize_approx {approx / 1e9:.1f} GB × "
                f"{DISK_HEADROOM_MULTIPLIER}), have {free / 1e9:.1f} GB free"
            )

    def _download(self, url: str, content_id: str, work_dir: Path) -> Path:
        outtmpl = str(work_dir / f"{content_id}.%(ext)s")
        ydl_opts = {
            "outtmpl": outtmpl,
            "format": EXTRACTOR_FORMAT_SELECTOR,
            "cookiefile": EXTRACTOR_COOKIE_FILE,
            "simulate": False,
            "noplaylist": True,
            # Enable Node as a JS runtime so yt-dlp's EJS solver can handle
            # YouTube's n-challenge. Default-enabled runtime is deno; we
            # ship nodejs in the image instead. See Dockerfile + extractor.txt
            # (yt-dlp-ejs). Without this, only storyboard formats are
            # returned and the format selector above fails.
            "js_runtimes": {"node": {}},
        }
        with YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])
        matches = sorted(work_dir.glob(f"{content_id}.*"))
        if not matches:
            raise FileNotFoundError(f"yt-dlp produced no output for {content_id}")
        return matches[0]

    def _extract_audio(self, input_file: Path, output_audio_file: Path) -> None:
        try:
            (
                ffmpeg
                .input(str(input_file))
                .output(str(output_audio_file), vn=None, acodec="copy", y=None)
                .run(overwrite_output=True)
            )
        except ffmpeg.Error as e:
            stderr = e.stderr.decode(errors="replace") if e.stderr else ""
            raise RuntimeError(f"ffmpeg failed: {stderr}") from e


if __name__ == "__main__":
    try:
        ExtractorQueueHandler().listen()
    except Exception as err:
        sentry_sdk.capture_exception(err)
        raise
