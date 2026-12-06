"""Pipeline stage orchestration — ingest → dispatch → cache/force semantics.

Lives outside the routers package because the logic is consumed by both the
`/content` endpoint and the admin "re-submit" action. Routers stay thin.
"""
import functools
import json
import logging

from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404

from .models import (
    BlobType, ContentItem, ContentType, Job, JobStage, JobStatus,
    ProcessingStatus, Source, SourceKind,
)
from .schemas import ContentSubmitRequest, ContentSubmitResponse, JobResponse

logger = logging.getLogger("junctura.api")


# For each forced stage, all listed stages must also be redone. Keeps the
# dependency graph explicit in one place.
STAGE_DOWNSTREAM = {
    JobStage.EXTRACT: {JobStage.TRANSCRIBE, JobStage.SUMMARIZE},
    JobStage.TRANSCRIBE: {JobStage.SUMMARIZE},
    JobStage.CHUNK: {JobStage.SUMMARIZE},
}

STAGE_TO_QUEUE = {
    JobStage.EXTRACT: "extractor",
    JobStage.TRANSCRIBE: "transcriber",
    JobStage.SUMMARIZE: "summarizer",
}

STAGE_MAP_BY_TYPE = {
    ContentType.VIDEO: [JobStage.EXTRACT, JobStage.TRANSCRIBE, JobStage.SUMMARIZE],
    ContentType.AUDIO: [JobStage.EXTRACT, JobStage.TRANSCRIBE, JobStage.SUMMARIZE],
    ContentType.TEXT: [JobStage.CHUNK, JobStage.SUMMARIZE],
    ContentType.STRUCTURED: [JobStage.NORMALIZE],
}


def job_response(j: Job) -> JobResponse:
    return JobResponse(
        id=j.id, stage=j.stage, status=j.status,
        started_at=j.started_at, finished_at=j.finished_at,
        error=j.error,
    )


@functools.cache
def _minio():
    """
    Lazy MinIO client — one per worker process. Cached so Django boots even
    when MinIO env is incomplete (the client is only built on first call).
    """
    from queues.minio_client import MinioClient
    return MinioClient(
        endpoint=settings.MINIO_ENDPOINT,
        access_key=settings.MINIO_ACCESS_KEY,
        secret_key=settings.MINIO_SECRET_KEY,
    )


def _artifact_present(item: ContentItem, stage: str) -> bool:
    """
    True if downstream artefacts of `stage` exist. Used to decide whether an
    existing ContentItem can skip a stage that is otherwise marked pending.
    MinIO is consulted for blob stages only if the Blob row already points at
    an object — belt-and-braces since the row is our source of truth.
    """
    if stage == JobStage.EXTRACT:
        blob = item.blobs.filter(blob_type=BlobType.EXTRACTED_AUDIO).first()
        if not blob:
            return False
        try:
            return _minio().stat(blob.bucket, blob.storage_key)
        except Exception:
            # MinIO down or mis-configured → fall back to DB row existence.
            return True
    if stage == JobStage.TRANSCRIBE:
        return item.transcriptions.exists()
    if stage == JobStage.SUMMARIZE:
        return item.summaries.exists()
    return False


def _publish(routing_key: str, payload: dict) -> None:
    from queues.amqp_connection_manager import AMQPConnectionManager
    cm = AMQPConnectionManager()
    cm.publish_to_queue(routing_key=routing_key, message=json.dumps(payload))


def _next_message_for(item: ContentItem, stage: str) -> dict:
    payload = {"content_id": item.content_id, "source_url": item.source_url}
    if stage == JobStage.TRANSCRIBE:
        blob = item.blobs.filter(blob_type=BlobType.EXTRACTED_AUDIO).first()
        if blob:
            payload["audio_blob_key"] = blob.storage_key
            payload["audio_bucket"] = blob.bucket
    return payload


def submit_content_internal(payload: ContentSubmitRequest) -> ContentSubmitResponse:
    """
    Shared submit logic — reused by admin resubmit action, the API, and
    any future callers. Publishes to RabbitMQ only if work is actually
    needed (cache + force semantics live here).
    """
    content_id = ContentItem.compute_content_id(payload.source_url)

    if payload.source_id:
        source = get_object_or_404(Source, id=payload.source_id)
    else:
        source, _ = Source.objects.get_or_create(
            uri=payload.source_url,
            source_kind=SourceKind.YOUTUBE_VIDEO,
            defaults={"name": payload.title or payload.source_url[:100]},
        )

    with transaction.atomic():
        item, created = ContentItem.objects.get_or_create(
            content_id=content_id,
            defaults={
                "source": source,
                "content_type": payload.content_type,
                "source_url": payload.source_url,
                "title": payload.title,
                "processing_status": ProcessingStatus.PENDING,
            },
        )

        needed_stages = STAGE_MAP_BY_TYPE.get(payload.content_type, [JobStage.NORMALIZE])
        needed_set = set(needed_stages)

        if payload.force or settings.JUNCTURA_DEFAULT_FORCE_REDO:
            redo = set(needed_stages)
        elif payload.force_stages:
            forced = {s for s in payload.force_stages if s in needed_set}
            redo = set(forced)
            for s in forced:
                redo |= STAGE_DOWNSTREAM.get(s, set())
            redo &= needed_set
        else:
            redo = set()

        jobs = []
        for stage in needed_stages:
            defaults = {}
            if stage in redo or not _artifact_present(item, stage):
                defaults = {
                    "status": JobStatus.PENDING,
                    "started_at": None,
                    "finished_at": None,
                    "error": "",
                    "worker_id": "",
                }
            job, _ = Job.objects.update_or_create(
                content_item=item, stage=stage, defaults=defaults,
            )
            jobs.append(job)

        # Pick the first stage that is not yet DONE.
        ordered = sorted(jobs, key=lambda j: needed_stages.index(j.stage))
        first_pending = next((j for j in ordered if j.status != JobStatus.DONE), None)

        if first_pending is None:
            item.processing_status = ProcessingStatus.COMPLETED
            item.save(update_fields=["processing_status"])
            return ContentSubmitResponse(
                content_item_id=item.id,
                content_id=content_id,
                source_id=source.id,
                cached=True,
                jobs=[job_response(j) for j in ordered],
                message="All stages already complete; no work dispatched.",
            )

        item.processing_status = ProcessingStatus.PENDING
        item.save(update_fields=["processing_status"])

    # Publish outside the transaction — we'd rather the DB be correct than
    # fail the whole submit because RabbitMQ hiccuped for a second.
    queue = STAGE_TO_QUEUE[first_pending.stage]
    body = _next_message_for(item, first_pending.stage)
    try:
        _publish(queue, body)
    except Exception:
        logger.exception("Failed to publish to %s queue for %s", queue, content_id)

    return ContentSubmitResponse(
        content_item_id=item.id,
        content_id=content_id,
        source_id=source.id,
        cached=False,
        jobs=[job_response(j) for j in ordered],
        message=(
            f"{'Created' if created else 'Updated'} content item; "
            f"dispatched to {queue} queue."
        ),
    )
